"""Memory 关键词、语义与混合检索编排。"""

from datetime import UTC, datetime
from time import perf_counter
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.embedding.exceptions import EmbeddingError
from app.memory.retrieval.ranking import MemoryRankingPolicy
from app.memory.retrieval.repository import MemoryRetrievalRepository
from app.memory.retrieval.schemas import (
    MemoryRecallCandidate,
    MemoryRetrievalMode,
    MemoryRetrievalQuery,
    MemoryRetrievalResponse,
    MemoryRetrievalResult,
)
from app.memory.storage.embedding import MemoryEmbeddingService
from app.repositories.memory_audit_repository import (
    MemoryAuditRepository,
    MemoryUserSettingRepository,
)


class MemoryRetriever:
    """先数据库权限过滤和多路召回，再归一化排序并返回 Top-K。"""

    def __init__(
        self,
        session: AsyncSession,
        embedding_service: MemoryEmbeddingService,
        settings: Settings,
        *,
        ranking_policy: MemoryRankingPolicy | None = None,
    ) -> None:
        self.session = session
        self.repository = MemoryRetrievalRepository(session)
        self.audit = MemoryAuditRepository(session)
        self.user_settings = MemoryUserSettingRepository(session)
        self.embedding_service = embedding_service
        self.settings = settings
        self.ranking_policy = ranking_policy or MemoryRankingPolicy.from_settings(
            settings
        )

    async def retrieve(
        self,
        request: MemoryRetrievalQuery,
        *,
        now: datetime | None = None,
    ) -> MemoryRetrievalResponse:
        started = perf_counter()
        current_time = now or datetime.now(UTC)
        if current_time.tzinfo is None or current_time.utcoffset() is None:
            raise ValueError("retrieval time must be timezone-aware")
        user_setting = await self.user_settings.get(request.user_id)
        if user_setting is not None and not user_setting.memory_enabled:
            await self.session.rollback()
            return MemoryRetrievalResponse(
                results=(),
                mode=request.mode,
                semantic_status="skipped",
                keyword_candidate_count=0,
                semantic_candidate_count=0,
                retrieval_ms=round((perf_counter() - started) * 1_000, 3),
            )
        top_k = request.top_k or (
            user_setting.retrieval_top_k
            if user_setting is not None
            else self.settings.memory_retrieval_default_top_k
        )
        minimum_relevance = (
            request.minimum_relevance
            if request.minimum_relevance is not None
            else self.settings.memory_retrieval_minimum_relevance
        )
        if top_k > self.settings.memory_retrieval_max_top_k:
            raise ValueError("top_k exceeds the deployment maximum")
        # Embedding 网络调用前结束用户设置读取事务。
        await self.session.rollback()
        candidate_limit = min(
            top_k * self.settings.memory_retrieval_oversample_factor,
            self.settings.memory_retrieval_max_top_k
            * self.settings.memory_retrieval_oversample_factor,
        )

        semantic_status = "skipped"
        query_model: str | None = None
        keyword_candidates: list[MemoryRecallCandidate] = []
        semantic_candidates: list[MemoryRecallCandidate] = []

        if request.mode in {
            MemoryRetrievalMode.SEMANTIC,
            MemoryRetrievalMode.HYBRID,
        }:
            try:
                embedded = await self.embedding_service.embed(request.query)
                query_model = embedded.model
                semantic_candidates = await self.repository.semantic_search(
                    user_id=request.user_id,
                    tenant_id=request.tenant_id,
                    query_vector=list(embedded.vector),
                    scopes=request.scopes,
                    conversation_id=request.conversation_id,
                    now=current_time,
                    limit=candidate_limit,
                    embedding_provider=embedded.provider,
                    embedding_model=embedded.model,
                    embedding_dimension=embedded.dimension,
                )
                semantic_status = "applied"
            except EmbeddingError:
                if request.mode is MemoryRetrievalMode.SEMANTIC:
                    await self.session.rollback()
                    raise
                # Hybrid 明确降级为关键词检索，不制造向量或 Mock 分数。
                semantic_status = "unavailable"

        if request.mode in {
            MemoryRetrievalMode.KEYWORD,
            MemoryRetrievalMode.HYBRID,
        }:
            keyword_candidates = await self.repository.keyword_search(
                user_id=request.user_id,
                tenant_id=request.tenant_id,
                query=request.query,
                scopes=request.scopes,
                conversation_id=request.conversation_id,
                now=current_time,
                limit=candidate_limit,
            )

        merged = self._merge_candidates(keyword_candidates, semantic_candidates)
        scored = []
        for candidate in merged.values():
            relevance, factors = self.ranking_policy.score(
                candidate, now=current_time
            )
            if relevance < minimum_relevance:
                continue
            scored.append((relevance, candidate, factors))
        scored.sort(key=lambda item: (-item[0], str(item[1].memory_id)))
        selected = scored[:top_k]
        results = tuple(
            MemoryRetrievalResult(
                memory_id=candidate.memory_id,
                content=candidate.content,
                memory_type=candidate.memory_type,
                memory_scope=candidate.memory_scope,
                relevance_score=relevance,
                confidence_score=candidate.confidence_score,
                source_reference=candidate.source_reference,
                keyword_score=candidate.keyword_score,
                semantic_score=candidate.semantic_score,
                ranking_factors=factors,
            )
            for relevance, candidate, factors in selected
        )

        try:
            await self.repository.record_access(
                user_id=request.user_id,
                tenant_id=request.tenant_id,
                memory_ids=tuple(item.memory_id for item in results),
                now=current_time,
            )
            for item in results:
                await self.audit.append(
                    memory_id=item.memory_id,
                    user_id=request.user_id,
                    request_id=request.request_id,
                    event_type="retrieve",
                    actor_type="system",
                    reason_code="top_k_selected",
                    event_data={
                        "relevance_score": item.relevance_score,
                        "mode": request.mode.value,
                    },
                )
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

        return MemoryRetrievalResponse(
            results=results,
            mode=request.mode,
            query_model=query_model,
            semantic_status=semantic_status,
            keyword_candidate_count=len(keyword_candidates),
            semantic_candidate_count=len(semantic_candidates),
            retrieval_ms=round((perf_counter() - started) * 1_000, 3),
        )

    @staticmethod
    def _merge_candidates(
        keyword: list[MemoryRecallCandidate],
        semantic: list[MemoryRecallCandidate],
    ) -> dict[UUID, MemoryRecallCandidate]:
        """按 memory_id 去重，并保留每个召回通道的最高分。"""

        merged = {item.memory_id: item for item in keyword}
        for item in semantic:
            current = merged.get(item.memory_id)
            if current is None:
                merged[item.memory_id] = item
                continue
            merged[item.memory_id] = current.model_copy(
                update={
                    "semantic_score": max(
                        value
                        for value in (
                            current.semantic_score,
                            item.semantic_score,
                        )
                        if value is not None
                    ),
                    "keyword_score": max(
                        value
                        for value in (
                            current.keyword_score,
                            item.keyword_score,
                        )
                        if value is not None
                    )
                    if any(
                        value is not None
                        for value in (current.keyword_score, item.keyword_score)
                    )
                    else None,
                }
            )
        return merged
