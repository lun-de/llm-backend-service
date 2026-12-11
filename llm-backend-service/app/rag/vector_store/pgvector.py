"""PostgreSQL pgvector 原生 cosine 检索。"""

from uuid import UUID

from sqlalchemy import Select, cast, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.rag.vector_store.base import (
    BaseVectorStore,
    VectorSearchFilter,
    VectorSearchResult,
)


class PgVectorStore(BaseVectorStore):
    """只把候选结果取回 Python，距离计算和过滤全部在 PostgreSQL 执行。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def build_search_statement(
        *,
        knowledge_base_id: UUID,
        query_vector: list[float],
        limit: int,
        filters: VectorSearchFilter,
    ) -> Select:
        """构造在 PostgreSQL 内完成过滤、距离排序和 LIMIT 的查询。

        pgvector 的 cosine distance 越小越相似，因此 SQL 使用升序；对外展示时
        再换算成 ``similarity = 1 - distance``，相似度越大排名越靠前。
        """

        # SQL 对应的核心表达式是 embedding <=> query_vector。计算发生在数据库，
        # 不会把知识库的全部向量加载到 Python 内存后再逐个比较。
        distance = DocumentChunk.embedding.cosine_distance(query_vector).label("distance")
        statement = (
            select(DocumentChunk, Document.filename, Document.file_type, distance)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.knowledge_base_id == knowledge_base_id,
                DocumentChunk.tenant_id == filters.tenant_id,
                Document.tenant_id == filters.tenant_id,
                Document.status == "ready",
                Document.security_status == "safe",
                DocumentChunk.embedding.is_not(None),
            )
        )
        # 所有过滤条件均来自 Pydantic 白名单 Schema，并被翻译为参数化 SQL。
        # document_ids/file_type 使用普通列，页码和章节使用 JSONB 包含运算符 @>。
        if filters.document_ids:
            statement = statement.where(Document.id.in_(filters.document_ids))
        if filters.file_type is not None:
            statement = statement.where(Document.file_type == filters.file_type)
        if filters.page_number is not None:
            statement = statement.where(
                DocumentChunk.chunk_metadata.op("@>")(
                    cast({"page_numbers": [filters.page_number]}, JSONB)
                )
            )
        if filters.section is not None:
            statement = statement.where(
                DocumentChunk.chunk_metadata.op("@>")(
                    cast({"sections": [filters.section]}, JSONB)
                )
            )
        # distance 相同则用 chunk UUID 稳定排序，保证重复请求顺序可预测。
        # LIMIT 是 oversampling 后的候选上限，不一定等于客户端最终 top_k。
        return statement.order_by(distance.asc(), DocumentChunk.id.asc()).limit(limit)

    async def search(
        self,
        *,
        knowledge_base_id: UUID,
        query_vector: list[float],
        limit: int,
        filters: VectorSearchFilter,
    ) -> list[VectorSearchResult]:
        statement = self.build_search_statement(
            knowledge_base_id=knowledge_base_id,
            query_vector=query_vector,
            limit=limit,
            filters=filters,
        )
        rows = (await self.session.execute(statement)).all()
        results: list[VectorSearchResult] = []
        for chunk, filename, file_type, raw_distance in rows:
            distance = float(raw_distance)
            # pgvector 返回距离；业务层统一使用“越大越相关”的 similarity。
            results.append(
                VectorSearchResult(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    knowledge_base_id=chunk.knowledge_base_id,
                    filename=filename,
                    file_type=file_type,
                    chunk_index=chunk.chunk_index,
                    content=chunk.content,
                    token_count=chunk.token_count,
                    metadata=chunk.chunk_metadata,
                    distance=distance,
                    similarity=1.0 - distance,
                )
            )
        return results
