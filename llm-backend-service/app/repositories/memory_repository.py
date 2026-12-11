"""Memory 数据访问；每个读写入口都显式携带 user_id。"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

import math

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.memory.core import MemoryCreate, MemoryStatus, MemoryType, MemoryScope
from app.memory.core.schemas import memory_content_hash, normalize_memory_content
from app.models.memory import Memory


class MemoryRepository:
    """只执行数据库操作；提交和回滚由后续 Memory Service/Manager 负责。"""

    def __init__(self, session: AsyncSession, tenant_id: str = "dev-tenant") -> None:
        self.session = session
        # tenant_id 只能由上层可信 SecurityContext 注入；Repository 对所有查询强制复用。
        self.tenant_id = tenant_id

    async def create(
        self,
        draft: MemoryCreate,
        *,
        embedding_provider: str,
        embedding_model: str,
        embedding_dimension: int = 512,
        embedding: list[float] | None = None,
    ) -> Memory:
        """在调用方事务内创建已通过 Core 校验的记录。"""

        if embedding_dimension != 512:
            raise ValueError("memory embedding dimension must be 512")
        if embedding is not None and len(embedding) != embedding_dimension:
            raise ValueError("memory embedding length does not match dimension")
        memory = Memory(
            tenant_id=self.tenant_id,
            user_id=draft.user_id,
            conversation_id=draft.conversation_id,
            memory_type=draft.memory_type.value,
            memory_scope=draft.memory_scope.value,
            content=draft.content,
            summary=draft.summary,
            structured_data=draft.structured_data,
            importance_score=Decimal(str(draft.importance_score)),
            confidence_score=Decimal(str(draft.confidence_score)),
            source_type=draft.source_type.value,
            source_reference=draft.source_reference.model_dump(mode="json", exclude_none=True),
            status=MemoryStatus.ACTIVE.value,
            normalized_content=normalize_memory_content(draft.content),
            content_hash=memory_content_hash(
                memory_type=draft.memory_type, content=draft.content
            ),
            search_vector=self._search_vector(draft.content),
            embedding=embedding,
            embedding_provider=embedding_provider,
            embedding_model=embedding_model,
            embedding_dimension=embedding_dimension,
            expires_at=draft.expires_at,
        )
        self.session.add(memory)
        await self.session.flush()
        await self.session.refresh(memory)
        return memory

    async def find_active_duplicate(
        self, *, user_id: str, memory_type: MemoryType, content: str
    ) -> Memory | None:
        """按数据库唯一键同样的规则查找当前有效重复项。"""

        result = await self.session.execute(
            select(Memory).where(
                Memory.user_id == user_id,
                Memory.tenant_id == self.tenant_id,
                Memory.memory_type == memory_type.value,
                Memory.content_hash
                == memory_content_hash(memory_type=memory_type, content=content),
                Memory.status == MemoryStatus.ACTIVE.value,
            )
        )
        return result.scalar_one_or_none()

    async def revise_active(
        self,
        memory_id: UUID,
        user_id: str,
        *,
        expected_version: int,
        memory_type: MemoryType,
        content: str,
        summary: str | None,
        structured_data: dict,
        importance_score: float,
        confidence_score: float,
        source_type: str,
        source_reference: dict,
        expires_at: datetime | None,
        embedding: list[float],
        embedding_provider: str,
        embedding_model: str,
        embedding_dimension: int,
    ) -> Memory | None:
        """使用 version 条件原子更新，返回 None 表示记录不存在或版本已变化。"""

        if embedding_dimension != 512 or len(embedding) != embedding_dimension:
            raise ValueError("memory embedding must contain exactly 512 values")
        statement = (
            update(Memory)
            .where(
                Memory.id == memory_id,
                Memory.user_id == user_id,
                Memory.tenant_id == self.tenant_id,
                Memory.status == MemoryStatus.ACTIVE.value,
                Memory.version == expected_version,
            )
            .values(
                content=content,
                summary=summary,
                structured_data=structured_data,
                importance_score=Decimal(str(importance_score)),
                confidence_score=Decimal(str(confidence_score)),
                source_type=source_type,
                source_reference=source_reference,
                normalized_content=normalize_memory_content(content),
                content_hash=memory_content_hash(
                    memory_type=memory_type, content=content
                ),
                search_vector=self._search_vector(content),
                embedding=embedding,
                embedding_provider=embedding_provider,
                embedding_model=embedding_model,
                embedding_dimension=embedding_dimension,
                expires_at=expires_at,
                version=Memory.version + 1,
                updated_at=func.now(),
            )
            .returning(Memory)
        )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def mark_deleted(
        self, memory_id: UUID, user_id: str, *, expected_version: int
    ) -> Memory | None:
        """逻辑删除有效记录，并通过 version 防止覆盖并发更新。"""

        result = await self.session.execute(
            update(Memory)
            .where(
                Memory.id == memory_id,
                Memory.user_id == user_id,
                Memory.tenant_id == self.tenant_id,
                Memory.status == MemoryStatus.ACTIVE.value,
                Memory.version == expected_version,
            )
            .values(
                status=MemoryStatus.DELETED.value,
                embedding=None,
                search_vector=None,
                deleted_at=func.now(),
                version=Memory.version + 1,
                updated_at=func.now(),
            )
            .returning(Memory)
        )
        return result.scalar_one_or_none()

    async def mark_superseded(
        self, memory_id: UUID, user_id: str, *, expected_version: int
    ) -> Memory | None:
        """保留旧记录正文和向量，但从有效检索范围移除。"""

        result = await self.session.execute(
            update(Memory)
            .where(
                Memory.id == memory_id,
                Memory.user_id == user_id,
                Memory.tenant_id == self.tenant_id,
                Memory.status == MemoryStatus.ACTIVE.value,
                Memory.version == expected_version,
            )
            .values(
                status=MemoryStatus.SUPERSEDED.value,
                version=Memory.version + 1,
                updated_at=func.now(),
            )
            .returning(Memory)
        )
        return result.scalar_one_or_none()

    async def mark_expired(
        self, memory_id: UUID, user_id: str, *, expected_version: int
    ) -> Memory | None:
        result = await self.session.execute(
            update(Memory)
            .where(
                Memory.id == memory_id,
                Memory.user_id == user_id,
                Memory.tenant_id == self.tenant_id,
                Memory.status == MemoryStatus.ACTIVE.value,
                Memory.version == expected_version,
            )
            .values(
                status=MemoryStatus.EXPIRED.value,
                version=Memory.version + 1,
                updated_at=func.now(),
            )
            .returning(Memory)
        )
        return result.scalar_one_or_none()

    async def find_similar_active(
        self,
        *,
        user_id: str,
        memory_type: MemoryType,
        memory_scope: MemoryScope,
        conversation_id: UUID | None,
        query_vector: list[float],
        embedding_provider: str,
        embedding_model: str,
        embedding_dimension: int,
        limit: int,
    ) -> list[tuple[Memory, float]]:
        """在用户/Scope 范围内查语义近邻，生产环境由 pgvector 排序。"""

        conditions = (
            Memory.user_id == user_id,
            Memory.tenant_id == self.tenant_id,
            Memory.memory_type == memory_type.value,
            Memory.memory_scope == memory_scope.value,
            Memory.status == MemoryStatus.ACTIVE.value,
            or_(Memory.expires_at.is_(None), Memory.expires_at > func.now()),
            Memory.embedding.is_not(None),
            Memory.embedding_provider == embedding_provider,
            Memory.embedding_model == embedding_model,
            Memory.embedding_dimension == embedding_dimension,
        )
        if memory_scope == MemoryScope.SESSION:
            conditions += (Memory.conversation_id == conversation_id,)
        if self.session.get_bind().dialect.name == "postgresql":
            distance = Memory.embedding.cosine_distance(query_vector).label("distance")
            rows = (
                await self.session.execute(
                    select(Memory, distance)
                    .where(*conditions)
                    .order_by(distance, Memory.id)
                    .limit(limit)
                )
            ).all()
            return [(item, 1.0 - float(distance_value)) for item, distance_value in rows]

        items = list(
            (await self.session.execute(select(Memory).where(*conditions))).scalars()
        )
        scored = [
            (item, self._cosine_similarity(item.embedding, query_vector))
            for item in items
        ]
        scored.sort(key=lambda pair: (-pair[1], str(pair[0].id)))
        return scored[:limit]

    async def expire_due(
        self, *, now: datetime, limit: int
    ) -> tuple[tuple[UUID, str, int], ...]:
        """分批把到期有效记忆转为 expired，避免一次更新锁定过多行。"""

        due = tuple(
            (
                await self.session.execute(
                    select(Memory.id, Memory.user_id, Memory.version)
                    .where(
                        Memory.status == MemoryStatus.ACTIVE.value,
                        Memory.expires_at.is_not(None),
                        Memory.expires_at <= now,
                    )
                    .order_by(Memory.expires_at, Memory.id)
                    .limit(limit)
                )
            ).all()
        )
        if not due:
            return ()
        ids = tuple(item[0] for item in due)
        await self.session.execute(
            update(Memory)
            .where(
                Memory.id.in_(ids),
                Memory.status == MemoryStatus.ACTIVE.value,
            )
            .values(
                status=MemoryStatus.EXPIRED.value,
                version=Memory.version + 1,
                updated_at=func.now(),
            )
        )
        return due

    async def expire_session(
        self, *, user_id: str, conversation_id: UUID
    ) -> tuple[UUID, ...]:
        """任务/会话结束时只终止该用户该会话的短期 Memory。"""

        ids = tuple(
            (
                await self.session.execute(
                    select(Memory.id).where(
                        Memory.user_id == user_id,
                        Memory.tenant_id == self.tenant_id,
                        Memory.conversation_id == conversation_id,
                        Memory.memory_scope == MemoryScope.SESSION.value,
                        Memory.status == MemoryStatus.ACTIVE.value,
                    )
                )
            ).scalars()
        )
        if not ids:
            return ()
        await self.session.execute(
            update(Memory)
            .where(
                Memory.id.in_(ids),
                Memory.status == MemoryStatus.ACTIVE.value,
            )
            .values(
                status=MemoryStatus.EXPIRED.value,
                version=Memory.version + 1,
                updated_at=func.now(),
            )
        )
        return ids

    async def clear_scope(
        self,
        *,
        user_id: str,
        memory_scope: MemoryScope,
        conversation_id: UUID | None = None,
    ) -> tuple[UUID, ...]:
        """逻辑删除指定用户范围，并同步清空向量/全文索引列。"""

        conditions = [
            Memory.user_id == user_id,
            Memory.tenant_id == self.tenant_id,
            Memory.memory_scope == memory_scope.value,
            Memory.status == MemoryStatus.ACTIVE.value,
        ]
        if memory_scope == MemoryScope.SESSION:
            if conversation_id is None:
                raise ValueError("clearing session memory requires conversation_id")
            conditions.append(Memory.conversation_id == conversation_id)
        ids = tuple(
            (await self.session.execute(select(Memory.id).where(*conditions))).scalars()
        )
        if not ids:
            return ()
        await self.session.execute(
            update(Memory)
            .where(Memory.id.in_(ids), Memory.status == MemoryStatus.ACTIVE.value)
            .values(
                status=MemoryStatus.DELETED.value,
                embedding=None,
                search_vector=None,
                deleted_at=func.now(),
                version=Memory.version + 1,
                updated_at=func.now(),
            )
        )
        return ids

    async def get_for_user(
        self, memory_id: UUID, user_id: str, *, include_deleted: bool = False
    ) -> Memory | None:
        statement = select(Memory).where(
            Memory.id == memory_id,
            Memory.user_id == user_id,
            Memory.tenant_id == self.tenant_id,
        )
        if not include_deleted:
            statement = statement.where(Memory.status != MemoryStatus.DELETED.value)
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def list_for_user(
        self,
        user_id: str,
        *,
        limit: int,
        offset: int,
        memory_type: MemoryType | None = None,
        memory_scope: MemoryScope | None = None,
        status: MemoryStatus = MemoryStatus.ACTIVE,
    ) -> list[Memory]:
        statement = select(Memory).where(
            Memory.user_id == user_id,
            Memory.tenant_id == self.tenant_id,
            Memory.status == status.value,
        )
        if memory_type is not None:
            statement = statement.where(Memory.memory_type == memory_type.value)
        if memory_scope is not None:
            statement = statement.where(Memory.memory_scope == memory_scope.value)
        result = await self.session.execute(
            statement.order_by(Memory.updated_at.desc(), Memory.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars())

    async def count_for_user(
        self, user_id: str, *, status: MemoryStatus = MemoryStatus.ACTIVE
    ) -> int:
        result = await self.session.execute(
            select(func.count(Memory.id)).where(
                Memory.user_id == user_id,
                Memory.tenant_id == self.tenant_id,
                Memory.status == status.value,
            )
        )
        return int(result.scalar_one())

    def _search_vector(self, content: str):
        """SQLite 保存可测试文本；PostgreSQL 写入真正的 simple tsvector。"""

        bind = self.session.get_bind()
        if bind.dialect.name == "sqlite":
            return normalize_memory_content(content)
        return func.to_tsvector("simple", content)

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
