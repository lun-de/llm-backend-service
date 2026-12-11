"""Knowledge Base 数据访问；所有查询都显式携带 owner_id。"""

from uuid import UUID

from datetime import UTC, datetime

from sqlalchemy import and_, delete, exists, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_base import KnowledgeBase, KnowledgeBaseACL
from app.models.security import SecurityGroupMember


class KnowledgeBaseRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, **values: object) -> KnowledgeBase:
        knowledge_base = KnowledgeBase(**values)
        self.session.add(knowledge_base)
        await self.session.flush()
        await self.session.refresh(knowledge_base)
        return knowledge_base

    async def get_for_owner(
        self, knowledge_base_id: UUID, owner_id: str, tenant_id: str = "dev-tenant"
    ) -> KnowledgeBase | None:
        result = await self.session.execute(
            select(KnowledgeBase).where(
                KnowledgeBase.id == knowledge_base_id,
                KnowledgeBase.owner_id == owner_id,
                KnowledgeBase.tenant_id == tenant_id,
            )
        )
        return result.scalar_one_or_none()

    def _access_clause(self, *, user_id: str, tenant_id: str, action: str):
        now = datetime.now(UTC)
        member_allowed = exists(
            select(1)
            .select_from(KnowledgeBaseACL)
            .join(SecurityGroupMember, SecurityGroupMember.group_id == KnowledgeBaseACL.group_id)
            .where(
                KnowledgeBaseACL.knowledge_base_id == KnowledgeBase.id,
                KnowledgeBaseACL.tenant_id == tenant_id,
                KnowledgeBaseACL.action == action,
                KnowledgeBaseACL.effect == "allow",
                KnowledgeBaseACL.enabled.is_(True),
                SecurityGroupMember.tenant_id == tenant_id,
                SecurityGroupMember.user_id == user_id,
                SecurityGroupMember.status == "active",
                or_(SecurityGroupMember.expires_at.is_(None), SecurityGroupMember.expires_at > now),
            )
        )
        member_denied = exists(
            select(1)
            .select_from(KnowledgeBaseACL)
            .join(SecurityGroupMember, SecurityGroupMember.group_id == KnowledgeBaseACL.group_id)
            .where(
                KnowledgeBaseACL.knowledge_base_id == KnowledgeBase.id,
                KnowledgeBaseACL.tenant_id == tenant_id,
                KnowledgeBaseACL.action == action,
                KnowledgeBaseACL.effect == "deny",
                KnowledgeBaseACL.enabled.is_(True),
                SecurityGroupMember.tenant_id == tenant_id,
                SecurityGroupMember.user_id == user_id,
                SecurityGroupMember.status == "active",
                or_(SecurityGroupMember.expires_at.is_(None), SecurityGroupMember.expires_at > now),
            )
        )
        return and_(or_(KnowledgeBase.owner_id == user_id, and_(member_allowed, not_(member_denied))))

    async def get_accessible(
        self, knowledge_base_id: UUID, user_id: str, tenant_id: str, *, action: str = "read", admin: bool = False
    ) -> KnowledgeBase | None:
        condition = True if admin else self._access_clause(user_id=user_id, tenant_id=tenant_id, action=action)
        result = await self.session.execute(
            select(KnowledgeBase).where(KnowledgeBase.id == knowledge_base_id, KnowledgeBase.tenant_id == tenant_id, condition)
        )
        return result.scalar_one_or_none()

    async def list_for_owner(
        self, owner_id: str, *, limit: int, offset: int, tenant_id: str = "dev-tenant"
    ) -> list[KnowledgeBase]:
        result = await self.session.execute(
            select(KnowledgeBase)
            .where(KnowledgeBase.owner_id == owner_id, KnowledgeBase.tenant_id == tenant_id)
            .order_by(KnowledgeBase.updated_at.desc(), KnowledgeBase.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars())

    async def list_accessible(
        self, user_id: str, *, limit: int, offset: int, tenant_id: str, action: str = "read", admin: bool = False
    ) -> list[KnowledgeBase]:
        condition = True if admin else self._access_clause(user_id=user_id, tenant_id=tenant_id, action=action)
        result = await self.session.execute(
            select(KnowledgeBase).where(KnowledgeBase.tenant_id == tenant_id, condition)
            .order_by(KnowledgeBase.updated_at.desc(), KnowledgeBase.id.desc()).limit(limit).offset(offset)
        )
        return list(result.scalars())

    async def delete_for_owner(
        self, knowledge_base_id: UUID, owner_id: str, tenant_id: str = "dev-tenant"
    ) -> bool:
        result = await self.session.execute(
            delete(KnowledgeBase).where(
                KnowledgeBase.id == knowledge_base_id,
                KnowledgeBase.owner_id == owner_id,
                KnowledgeBase.tenant_id == tenant_id,
            )
        )
        return bool(result.rowcount)

    async def delete_accessible(
        self, knowledge_base_id: UUID, user_id: str, tenant_id: str, *, permissions: frozenset[str] = frozenset()
    ) -> bool:
        item = await self.get_accessible(
            knowledge_base_id, user_id, tenant_id, action="manage", admin="knowledge_base:manage_acl" in permissions
        )
        if item is None:
            return False
        result = await self.session.execute(delete(KnowledgeBase).where(KnowledgeBase.id == knowledge_base_id, KnowledgeBase.tenant_id == tenant_id))
        return bool(result.rowcount)
