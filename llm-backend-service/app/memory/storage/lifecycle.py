"""Memory 到期清理与会话结束策略。"""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.memory_audit_repository import MemoryAuditRepository
from app.repositories.memory_repository import MemoryRepository


class MemoryLifecycleService:
    """状态化过期而非物理删除，保留版本与审计边界。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = MemoryRepository(session)
        self.audit = MemoryAuditRepository(session)

    async def expire_due(
        self, *, now: datetime | None = None, batch_size: int = 500
    ) -> int:
        """将一批到期 Memory 标为 expired，可由定时任务重复调用。"""

        if not 1 <= batch_size <= 10_000:
            raise ValueError("batch_size must be between 1 and 10000")
        current_time = now or datetime.now(UTC)
        if current_time.tzinfo is None or current_time.utcoffset() is None:
            raise ValueError("expiration time must be timezone-aware")
        try:
            due = await self.repository.expire_due(
                now=current_time, limit=batch_size
            )
            for memory_id, user_id, old_version in due:
                await self.audit.append(
                    memory_id=memory_id,
                    user_id=user_id,
                    request_id=f"expiry:{current_time.isoformat()}"[:128],
                    event_type="expire",
                    actor_type="system",
                    reason_code="ttl_elapsed",
                    old_version=old_version,
                    new_version=old_version + 1,
                )
            await self.session.commit()
            return len(due)
        except Exception:
            await self.session.rollback()
            raise

    async def complete_conversation(
        self, *, user_id: str, conversation_id: UUID
    ) -> int:
        """默认任务结束策略：只过期该会话短期记忆，不影响长期 Memory。"""

        try:
            ids = await self.repository.expire_session(
                user_id=user_id, conversation_id=conversation_id
            )
            for memory_id in ids:
                await self.audit.append(
                    memory_id=memory_id,
                    user_id=user_id,
                    request_id=f"conversation:{conversation_id}",
                    event_type="expire",
                    actor_type="system",
                    reason_code="conversation_completed",
                )
            await self.session.commit()
            return len(ids)
        except Exception:
            await self.session.rollback()
            raise
