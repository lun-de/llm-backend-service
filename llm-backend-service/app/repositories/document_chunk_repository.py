"""DocumentChunk 批量写入、替换与有序查询。"""

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document_chunk import DocumentChunk
from app.rag.types import ChunkDraft


class DocumentChunkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def replace_for_document(
        self,
        *,
        document_id: UUID,
        knowledge_base_id: UUID,
        drafts: list[ChunkDraft],
        embeddings: list[list[float]],
        tenant_id: str = "dev-tenant",
    ) -> list[DocumentChunk]:
        """在调用方事务内删除旧版本并批量写入完整新版本。"""

        if len(drafts) != len(embeddings):
            raise ValueError("Chunk and embedding counts must match")

        await self.session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
        )
        chunks = [
            DocumentChunk(
                tenant_id=tenant_id,
                document_id=document_id,
                knowledge_base_id=knowledge_base_id,
                chunk_index=draft.chunk_index,
                content=draft.content,
                token_count=draft.token_count,
                chunk_metadata=draft.metadata,
                embedding=embedding,
            )
            for draft, embedding in zip(drafts, embeddings, strict=True)
        ]
        self.session.add_all(chunks)
        await self.session.flush()
        return chunks

    async def list_for_document(self, document_id: UUID) -> list[DocumentChunk]:
        result = await self.session.execute(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index.asc())
        )
        return list(result.scalars())

    async def delete_for_document(self, document_id: UUID) -> None:
        await self.session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
        )

    async def delete_for_knowledge_base(self, knowledge_base_id: UUID) -> None:
        await self.session.execute(
            delete(DocumentChunk).where(
                DocumentChunk.knowledge_base_id == knowledge_base_id
            )
        )
