"""Memory 追加式审计和用户设置数据访问。"""

from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.memory import MemoryAuditEvent, MemoryUserSetting


class MemoryAuditRepository:
    def __init__(self, session: AsyncSession, tenant_id: str = "dev-tenant") -> None:
        self.session = session
        self.tenant_id = tenant_id

    async def append(
        self,
        *,
        memory_id: UUID | None,
        user_id: str,
        request_id: str,
        event_type: str,
        actor_type: str,
        reason_code: str,
        old_version: int | None = None,
        new_version: int | None = None,
        event_data: dict | None = None,
    ) -> MemoryAuditEvent:
        event = MemoryAuditEvent(
            tenant_id=self.tenant_id,
            memory_id=memory_id,
            user_id=user_id,
            request_id=request_id,
            event_type=event_type,
            actor_type=actor_type,
            reason_code=reason_code,
            old_version=old_version,
            new_version=new_version,
            event_data=event_data or {},
        )
        self.session.add(event)
        await self.session.flush()
        return event

    async def list_for_memory(
        self, *, memory_id: UUID, user_id: str
    ) -> list[MemoryAuditEvent]:
        result = await self.session.execute(
            select(MemoryAuditEvent)
            .where(
                MemoryAuditEvent.memory_id == memory_id,
                MemoryAuditEvent.user_id == user_id,
                MemoryAuditEvent.tenant_id == self.tenant_id,
            )
            .order_by(MemoryAuditEvent.created_at, MemoryAuditEvent.id)
        )
        return list(result.scalars())


class MemoryUserSettingRepository:
    def __init__(self, session: AsyncSession, tenant_id: str = "dev-tenant") -> None:
        self.session = session
        self.tenant_id = tenant_id

    async def get(self, user_id: str) -> MemoryUserSetting | None:
        return await self.session.get(MemoryUserSetting, (self.tenant_id, user_id))

    async def create_default(
        self,
        *,
        user_id: str,
        allowed_types: list[str],
        short_term_ttl_seconds: int,
        retrieval_top_k: int,
        context_token_budget: int,
    ) -> MemoryUserSetting:
        item = MemoryUserSetting(
            tenant_id=self.tenant_id,
            user_id=user_id,
            memory_enabled=True,
            auto_extract_enabled=False,
            allowed_types=allowed_types,
            short_term_ttl_seconds=short_term_ttl_seconds,
            retrieval_top_k=retrieval_top_k,
            context_token_budget=context_token_budget,
            sensitive_policy="strict",
        )
        self.session.add(item)
        await self.session.flush()
        return item

    async def update(
        self,
        *,
        user_id: str,
        expected_version: int,
        memory_enabled: bool,
        auto_extract_enabled: bool,
        allowed_types: list[str],
        short_term_ttl_seconds: int,
        retrieval_top_k: int,
        context_token_budget: int,
    ) -> MemoryUserSetting | None:
        result = await self.session.execute(
            update(MemoryUserSetting)
            .where(
                MemoryUserSetting.user_id == user_id,
                MemoryUserSetting.tenant_id == self.tenant_id,
                MemoryUserSetting.version == expected_version,
            )
            .values(
                memory_enabled=memory_enabled,
                auto_extract_enabled=auto_extract_enabled,
                allowed_types=allowed_types,
                short_term_ttl_seconds=short_term_ttl_seconds,
                retrieval_top_k=retrieval_top_k,
                context_token_budget=context_token_budget,
                version=MemoryUserSetting.version + 1,
                updated_at=func.now(),
            )
            .returning(MemoryUserSetting)
        )
        return result.scalar_one_or_none()
