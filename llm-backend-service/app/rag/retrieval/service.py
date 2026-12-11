"""权限校验、Query Embedding、向量召回和阈值编排。"""

from dataclasses import replace
from time import perf_counter
from uuid import UUID

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.monitoring import MetricsRegistry
from app.embedding.service import EmbeddingService
from app.rag.retrieval.types import RetrievalResult, RetrievalSearchResult
from app.rag.rerank.base import BaseReranker
from app.rag.rerank.noop import NoOpReranker
from app.rag.vector_store.base import BaseVectorStore, VectorSearchFilter
from app.repositories.knowledge_base_repository import KnowledgeBaseRepository
from app.security.prompt import ContentTrustLevel, PromptInjectionDetector, UntrustedContent


class RetrievalService:
    """RAG 检索总编排。

    这里不直接编写 SQL，也不关心具体 Rerank 厂商。它负责把权限校验、
    Query Embedding、候选召回、相似度阈值、Rerank 和最终 Top-K 串起来。
    """

    def __init__(
        self,
        knowledge_bases: KnowledgeBaseRepository,
        embeddings: EmbeddingService,
        vector_store: BaseVectorStore,
        settings: Settings,
        metrics: MetricsRegistry | None = None,
        reranker: BaseReranker | None = None,
        prompt_detector: PromptInjectionDetector | None = None,
    ) -> None:
        self.knowledge_bases = knowledge_bases
        self.embeddings = embeddings
        self.vector_store = vector_store
        self.settings = settings
        self.metrics = metrics
        self.reranker = reranker or NoOpReranker()
        self.prompt_detector = prompt_detector or PromptInjectionDetector()

    async def search(
        self,
        *,
        owner_id: str,
        knowledge_base_id: UUID,
        query: str,
        top_k: int,
        similarity_threshold: float,
        filters: VectorSearchFilter,
        tenant_id: str = "dev-tenant",
        permissions: frozenset[str] = frozenset(),
    ) -> RetrievalSearchResult:
        """检索并返回至多 ``top_k`` 条可追溯 Chunk。

        注意：数据库召回的条数不是最终 top_k，而是
        ``top_k * oversample_factor``。多召回的候选先经过阈值过滤，再交给
        Reranker 选择最终 top_k，给未来的真实语义重排留出调整空间。
        """

        total_started = perf_counter()
        # 第 1 步：按 owner_id 查询，既做知识库存在性检查，也做数据权限隔离。
        # 对无权限用户同样返回 404，避免泄露其他用户的知识库是否存在。
        admin = "knowledge_base:manage_acl" in permissions
        knowledge_base = await self.knowledge_bases.get_accessible(
            knowledge_base_id, owner_id, tenant_id, action="read", admin=admin
        )
        if knowledge_base is None:
            raise AppError(
                "KNOWLEDGE_BASE_NOT_FOUND", "Knowledge base not found", status_code=404
            )
        if top_k > self.settings.rag_retrieval_max_top_k:
            raise AppError(
                "RETRIEVAL_TOP_K_EXCEEDED",
                "top_k exceeds the deployment limit",
                status_code=422,
            )
        if (
            knowledge_base.embedding_provider != self.settings.rag_embedding_provider
            or knowledge_base.embedding_model != self.settings.rag_embedding_model
            or knowledge_base.embedding_dimension != self.settings.rag_embedding_dimension
        ):
            raise AppError(
                "EMBEDDING_PROFILE_MISMATCH",
                "Knowledge base embedding profile is incompatible with this deployment",
                status_code=409,
            )

        # 第 2 步：问题必须使用与知识库入库时相同的 Provider、模型和维度
        # 生成 Query Vector，否则两边向量不在同一语义空间，分数没有意义。
        embedding_started = perf_counter()
        embedded = await self.embeddings.embed_texts([query])
        embedding_ms = (perf_counter() - embedding_started) * 1000

        search_started = perf_counter()
        # 第 3 步：候选召回采用 oversampling。例如 top_k=5、factor=3 时，
        # PostgreSQL 最多先取 15 条，而不是立刻只取 5 条。
        candidate_limit = min(
            top_k * self.settings.rag_retrieval_oversample_factor,
            self.settings.rag_retrieval_max_top_k
            * self.settings.rag_retrieval_oversample_factor,
        )
        candidates = await self.vector_store.search(
            knowledge_base_id=knowledge_base_id,
            query_vector=embedded.vectors[0],
            limit=candidate_limit,
            filters=replace(filters, tenant_id=tenant_id),
        )
        vector_search_ms = (perf_counter() - search_started) * 1000
        # 第 4 步：pgvector 已按 cosine distance 升序返回；这里把 distance
        # 转换后的 similarity 与阈值比较。低于阈值的候选不会进入 Rerank。
        thresholded = [
            RetrievalResult(
                chunk_id=item.chunk_id,
                document_id=item.document_id,
                knowledge_base_id=item.knowledge_base_id,
                filename=item.filename,
                file_type=item.file_type,
                chunk_index=item.chunk_index,
                content=item.content,
                token_count=item.token_count,
                metadata=item.metadata,
                retrieval_score=item.similarity,
            )
            for item in candidates
            if item.similarity >= similarity_threshold
            and not self.prompt_detector.detect(
                UntrustedContent.wrap(
                    item.content,
                    trust_level=ContentTrustLevel.RETRIEVED_UNTRUSTED,
                    source_type="rag_chunk",
                    source_id=str(item.chunk_id),
                )
            ).should_block
        ]

        # 第 5 步：Reranker 从阈值过滤后的候选中输出至多 top_k 条。
        # 当前生产实现是 NoOpReranker，只保留原顺序并标记 skipped；以后接入
        # 真实服务时，此处调用链和下游 Context Builder 无需改变。
        rerank_started = perf_counter()
        reranked = await self.reranker.rerank(
            query=query, candidates=thresholded, limit=top_k
        )
        self.reranker.validate_result(thresholded, reranked, limit=top_k)
        rerank_ms = (perf_counter() - rerank_started) * 1000
        # 把 Reranker 的排名信息合并回不可变 RetrievalResult，后续 Context
        # Builder 同时能看到向量召回分数、原始排名、重排排名和重排分数。
        selected = [
            replace(
                item.candidate,
                original_rank=item.original_rank,
                reranked_rank=item.reranked_rank,
                rerank_score=item.rerank_score,
            )
            for item in reranked.items
        ]
        retrieval_ms = (perf_counter() - total_started) * 1000
        if self.metrics is not None:
            self.metrics.retrieval_finished(
                seconds=retrieval_ms / 1000, result_count=len(selected)
            )
        applied_filters = {
            "document_ids": [str(value) for value in filters.document_ids],
            "file_type": filters.file_type,
            "page_number": filters.page_number,
            "section": filters.section,
            "tenant_enforced": True,
            "permission_filtered": True,
        }
        return RetrievalSearchResult(
            results=selected,
            query_model=embedded.model,
            embedding_ms=round(embedding_ms, 3),
            vector_search_ms=round(vector_search_ms, 3),
            rerank_ms=round(rerank_ms, 3),
            retrieval_ms=round(retrieval_ms, 3),
            rerank_applied=reranked.applied,
            rerank_status="applied" if reranked.applied else "skipped",
            rerank_provider=reranked.provider,
            rerank_model=reranked.model,
            applied_filters=applied_filters,
        )
