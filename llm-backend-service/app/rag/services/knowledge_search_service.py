"""供 Agent Tool 复用的只读知识检索 Service。"""

from dataclasses import asdict, replace
from uuid import UUID

from app.core.config import Settings
from app.rag.context.builder import RAGContextBuilder
from app.rag.retrieval.service import RetrievalService
from app.rag.term_definition import extract_term_definition
from app.rag.vector_store.base import VectorSearchFilter


class KnowledgeSearchService:
    """复用 Phase 9 检索与 Context Builder，并保留可验证来源。"""

    def __init__(
        self,
        *,
        retrieval: RetrievalService,
        context_builder: RAGContextBuilder,
        settings: Settings,
    ) -> None:
        self.retrieval = retrieval
        self.context_builder = context_builder
        self.settings = settings

    async def search(
        self,
        *,
        owner_id: str,
        knowledge_base_id: UUID,
        query: str,
        top_k: int | None = None,
        similarity_threshold: float | None = None,
    ) -> dict:
        result = await self.retrieval.search(
            owner_id=owner_id,
            knowledge_base_id=knowledge_base_id,
            query=query,
            top_k=top_k or self.settings.rag_retrieval_default_top_k,
            similarity_threshold=(
                similarity_threshold
                if similarity_threshold is not None
                else self.settings.rag_retrieval_default_similarity_threshold
            ),
            filters=VectorSearchFilter(),
        )
        context = self.context_builder.build(
            results=result.results,
            token_budget=self.settings.rag_context_token_budget,
        )
        direct_definition = extract_term_definition(query, context.text)
        return {
            "knowledge_base_id": knowledge_base_id,
            "query": query,
            "context": context.text,
            "direct_answer_hint": (
                {
                    "term": direct_definition.term,
                    "standard": direct_definition.standard,
                    "description": direct_definition.description,
                    "answer": direct_definition.answer,
                }
                if direct_definition
                else None
            ),
            "sources": [asdict(source) for source in context.sources],
            "retrieved_count": len(result.results),
            "included_count": len(context.sources),
            "omitted_count": context.omitted_count,
            "query_model": result.query_model,
            "rerank_applied": result.rerank_applied,
            "rerank_status": result.rerank_status,
            "rerank_provider": result.rerank_provider,
        }

    async def search_all(
        self,
        *,
        owner_id: str,
        query: str,
        top_k: int | None = None,
        similarity_threshold: float | None = None,
        tenant_id: str = "dev-tenant",
    ) -> dict:
        """跨当前用户全部知识库检索，并合并为一个可直接注入上下文的结果。

        Agent 场景通常只有自然语言问题，用户并不会先选择知识库。这里沿用
        RAG ``auto-chat`` 的权限边界：先按 owner/tenant 列出知识库，再逐库调用
        同一 RetrievalService，最后按最终得分合并 Top-K。这样不会绕过现有的
        embedding、阈值、Rerank 或租户隔离逻辑。
        """

        limit = top_k or self.settings.rag_retrieval_default_top_k
        threshold = (
            similarity_threshold
            if similarity_threshold is not None
            else self.settings.rag_retrieval_default_similarity_threshold
        )
        knowledge_bases = await self.retrieval.knowledge_bases.list_for_owner(
            owner_id, limit=100, offset=0, tenant_id=tenant_id
        )
        all_results = []
        embedding_ms = vector_search_ms = rerank_ms = retrieval_ms = 0.0
        rerank_applied = False
        rerank_provider = "none"
        query_model = self.settings.rag_embedding_model
        for knowledge_base in knowledge_bases:
            result = await self.retrieval.search(
                owner_id=owner_id,
                knowledge_base_id=knowledge_base.id,
                query=query,
                top_k=limit,
                similarity_threshold=threshold,
                filters=VectorSearchFilter(),
                tenant_id=tenant_id,
            )
            all_results.extend(result.results)
            query_model = result.query_model
            embedding_ms += result.embedding_ms
            vector_search_ms += result.vector_search_ms
            rerank_ms += result.rerank_ms
            retrieval_ms += result.retrieval_ms
            rerank_applied = rerank_applied or result.rerank_applied
            if result.rerank_applied:
                rerank_provider = result.rerank_provider

        ordered = sorted(
            all_results,
            key=lambda item: (
                -(item.rerank_score if item.rerank_score is not None else item.retrieval_score),
                str(item.knowledge_base_id),
                item.filename,
                item.chunk_index,
            ),
        )[:limit]
        selected = [
            replace(item, original_rank=index, reranked_rank=index)
            for index, item in enumerate(ordered, 1)
        ]
        context = self.context_builder.build(
            results=selected,
            token_budget=self.settings.rag_context_token_budget,
        )
        direct_definition = extract_term_definition(query, context.text)
        return {
            "knowledge_base_id": None,
            "knowledge_base_scope": "all_owned",
            "query": query,
            "context": context.text,
            "direct_answer_hint": (
                {
                    "term": direct_definition.term,
                    "standard": direct_definition.standard,
                    "description": direct_definition.description,
                    "answer": direct_definition.answer,
                }
                if direct_definition
                else None
            ),
            "sources": [asdict(source) for source in context.sources],
            "retrieved_count": len(all_results),
            "included_count": len(context.sources),
            "omitted_count": context.omitted_count,
            "query_model": query_model,
            "embedding_ms": round(embedding_ms, 3),
            "vector_search_ms": round(vector_search_ms, 3),
            "rerank_ms": round(rerank_ms, 3),
            "retrieval_ms": round(retrieval_ms, 3),
            "rerank_applied": rerank_applied,
            "rerank_status": "applied" if rerank_applied else "skipped",
            "rerank_provider": rerank_provider,
        }
