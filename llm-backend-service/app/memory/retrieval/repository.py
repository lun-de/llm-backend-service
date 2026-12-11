"""权限过滤先于召回的 Memory 关键词与 pgvector Repository。"""

import math
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.memory.core import MemoryScope, MemoryStatus
from app.memory.core.schemas import normalize_memory_content
from app.memory.retrieval.schemas import MemoryRecallCandidate
from app.models.memory import Memory


class MemoryRetrievalRepository:
    """生产环境在 PostgreSQL 内完成权限过滤、打分、排序和 LIMIT。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def keyword_search(
        self,
        *,
        user_id: str,
        tenant_id: str = "dev-tenant",
        query: str,
        scopes: tuple[MemoryScope, ...],
        conversation_id: UUID | None,
        now: datetime,
        limit: int,
    ) -> list[MemoryRecallCandidate]:
        normalized = normalize_memory_content(query)
        visible = self._visible_conditions(
            user_id=user_id,
            tenant_id=tenant_id,
            scopes=scopes,
            conversation_id=conversation_id,
            now=now,
        )
        contains = Memory.normalized_content.contains(normalized, autoescape=True)
        if self.session.get_bind().dialect.name == "postgresql":
            ts_query = func.plainto_tsquery("simple", query)
            ts_rank = func.ts_rank_cd(Memory.search_vector, ts_query)
            raw_score = case((contains, 1.0), else_=func.least(ts_rank, 1.0))
            match = or_(contains, Memory.search_vector.op("@@")(ts_query))
        else:
            # SQLite 仅用于单测；权限条件仍然全部在 SQL 中执行。
            raw_score = case((contains, 1.0), else_=0.0)
            match = contains
        rows = (
            await self.session.execute(
                select(Memory, raw_score.label("keyword_score"))
                .where(*visible, match)
                .order_by(raw_score.desc(), Memory.updated_at.desc(), Memory.id)
                .limit(limit)
            )
        ).all()
        return [self._candidate(item, keyword_score=float(score)) for item, score in rows]

    async def semantic_search(
        self,
        *,
        user_id: str,
        tenant_id: str = "dev-tenant",
        query_vector: list[float],
        scopes: tuple[MemoryScope, ...],
        conversation_id: UUID | None,
        now: datetime,
        limit: int,
        embedding_provider: str,
        embedding_model: str,
        embedding_dimension: int,
    ) -> list[MemoryRecallCandidate]:
        visible = self._visible_conditions(
            user_id=user_id,
            tenant_id=tenant_id,
            scopes=scopes,
            conversation_id=conversation_id,
            now=now,
        )
        profile = (
            Memory.embedding.is_not(None),
            Memory.embedding_provider == embedding_provider,
            Memory.embedding_model == embedding_model,
            Memory.embedding_dimension == embedding_dimension,
        )
        if self.session.get_bind().dialect.name == "postgresql":
            distance = Memory.embedding.cosine_distance(query_vector).label("distance")
            rows = (
                await self.session.execute(
                    select(Memory, distance)
                    .where(*visible, *profile)
                    .order_by(distance.asc(), Memory.id)
                    .limit(limit)
                )
            ).all()
            return [
                self._candidate(item, semantic_score=1.0 - float(distance_value))
                for item, distance_value in rows
            ]

        # pgvector 运算符不适用于 SQLite。测试回退仍先在 SQL 中执行全部权限、
        # Scope、状态、过期和 Embedding Profile 条件，再在小规模候选上算距离。
        items = list(
            (
                await self.session.execute(
                    select(Memory).where(*visible, *profile)
                )
            ).scalars()
        )
        scored = [
            (item, self._cosine_similarity(item.embedding, query_vector))
            for item in items
        ]
        scored.sort(key=lambda pair: (-pair[1], str(pair[0].id)))
        return [
            self._candidate(item, semantic_score=score)
            for item, score in scored[:limit]
        ]

    async def record_access(
        self, *, user_id: str, memory_ids: tuple[UUID, ...], now: datetime,
        tenant_id: str = "dev-tenant",
    ) -> int:
        if not memory_ids:
            return 0
        result = await self.session.execute(
            update(Memory)
            .where(
                Memory.tenant_id == tenant_id,
                Memory.user_id == user_id,
                Memory.id.in_(memory_ids),
                Memory.status == MemoryStatus.ACTIVE.value,
                or_(Memory.expires_at.is_(None), Memory.expires_at > now),
            )
            .values(
                access_count=Memory.access_count + 1,
                last_accessed_at=now,
            )
        )
        return int(result.rowcount or 0)

    @staticmethod
    def _visible_conditions(
        *,
        user_id: str,
        tenant_id: str = "dev-tenant",
        scopes: tuple[MemoryScope, ...],
        conversation_id: UUID | None,
        now: datetime,
    ) -> tuple:
        scope_conditions = []
        if MemoryScope.USER in scopes:
            scope_conditions.append(Memory.memory_scope == MemoryScope.USER.value)
        if MemoryScope.SESSION in scopes and conversation_id is not None:
            scope_conditions.append(
                and_(
                    Memory.memory_scope == MemoryScope.SESSION.value,
                    Memory.conversation_id == conversation_id,
                )
            )
        # Query Schema 保证至少有一个可执行 Scope，这里保持 fail-closed。
        scope_filter = or_(*scope_conditions) if scope_conditions else False
        return (
            Memory.tenant_id == tenant_id,
            Memory.user_id == user_id,
            Memory.status == MemoryStatus.ACTIVE.value,
            or_(Memory.expires_at.is_(None), Memory.expires_at > now),
            scope_filter,
        )

    @staticmethod
    def _candidate(
        item: Memory,
        *,
        keyword_score: float | None = None,
        semantic_score: float | None = None,
    ) -> MemoryRecallCandidate:
        return MemoryRecallCandidate(
            memory_id=item.id,
            content=item.content,
            memory_type=item.memory_type,
            memory_scope=item.memory_scope,
            confidence_score=float(item.confidence_score),
            importance_score=float(item.importance_score),
            source_reference=item.source_reference,
            updated_at=item.updated_at,
            last_accessed_at=item.last_accessed_at,
            access_count=item.access_count,
            keyword_score=keyword_score,
            semantic_score=semantic_score,
        )

    @staticmethod
    def _cosine_similarity(left: list[float], right: list[float]) -> float:
        if len(left) != len(right) or not left:
            return -1.0
        dot = sum(float(a) * float(b) for a, b in zip(left, right, strict=True))
        left_norm = math.sqrt(sum(float(value) ** 2 for value in left))
        right_norm = math.sqrt(sum(float(value) ** 2 for value in right))
        if left_norm == 0 or right_norm == 0:
            return 0.0
        return max(-1.0, min(1.0, dot / (left_norm * right_norm)))
