"""Knowledge Base Controller：仅负责 HTTP 契约与依赖组装。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.response import success
from app.core.exceptions import AppError
from app.security.context import SecurityContext
from app.security.dependencies import get_authorized_security_context as get_security_context
from app.db.session import get_db_session
from app.rag.services.knowledge_base_service import KnowledgeBaseService
from app.schemas.knowledge_base import KnowledgeBaseCreate
from app.models.knowledge_base import KnowledgeBase, KnowledgeBaseACL
from app.models.security import SecurityPermissionGroup, SecurityTenant
from app.security.audit import SecurityAuditService

router = APIRouter(prefix="/knowledge-bases", tags=["knowledge-bases"])


class ACLWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: UUID
    action: str = Field(pattern="^(read|write|manage)$")
    effect: str = Field(default="allow", pattern="^(allow|deny)$")


def get_knowledge_base_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> KnowledgeBaseService:
    return KnowledgeBaseService(session, request.app.state.settings)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_knowledge_base(
    payload: KnowledgeBaseCreate,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[KnowledgeBaseService, Depends(get_knowledge_base_service)],
) -> dict:
    item = await service.create(
        owner_id=security.user_id,
        tenant_id=security.tenant_id,
        name=payload.name,
        description=payload.description,
        chunk_strategy=payload.chunk_strategy,
        chunk_size=payload.chunk_size,
        chunk_overlap=payload.chunk_overlap,
    )
    return success(item.model_dump(mode="json"))


@router.get("")
async def list_knowledge_bases(
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[KnowledgeBaseService, Depends(get_knowledge_base_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    result = await service.list(
        owner_id=security.user_id, tenant_id=security.tenant_id, limit=limit, offset=offset,
        permissions=security.permissions,
    )
    return success(result.model_dump(mode="json"))


@router.get("/{knowledge_base_id}")
async def get_knowledge_base(
    knowledge_base_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[KnowledgeBaseService, Depends(get_knowledge_base_service)],
) -> dict:
    item = await service.get(
        knowledge_base_id=knowledge_base_id,
        owner_id=security.user_id,
        tenant_id=security.tenant_id,
        permissions=security.permissions,
    )
    return success(item.model_dump(mode="json"))


@router.delete("/{knowledge_base_id}")
async def delete_knowledge_base(
    knowledge_base_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[KnowledgeBaseService, Depends(get_knowledge_base_service)],
) -> dict:
    await service.delete(
        knowledge_base_id=knowledge_base_id,
        owner_id=security.user_id,
        tenant_id=security.tenant_id,
        permissions=security.permissions,
    )
    return success({"deleted": True, "knowledge_base_id": str(knowledge_base_id)})


@router.get("/{knowledge_base_id}/acl")
async def list_acl(
    knowledge_base_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    if "knowledge_base:manage_acl" not in security.permissions:
        raise AppError("SECURITY_PERMISSION_DENIED", "Permission denied", status_code=403)
    rows = (await session.execute(select(KnowledgeBaseACL).where(KnowledgeBaseACL.tenant_id == security.tenant_id, KnowledgeBaseACL.knowledge_base_id == knowledge_base_id).order_by(KnowledgeBaseACL.action, KnowledgeBaseACL.created_at))).scalars().all()
    return success([{"id": str(row.id), "group_id": str(row.group_id), "action": row.action, "effect": row.effect, "enabled": row.enabled, "created_by": row.created_by} for row in rows])


@router.post("/{knowledge_base_id}/acl", status_code=status.HTTP_201_CREATED)
async def grant_acl(
    knowledge_base_id: UUID,
    payload: ACLWrite,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    if "knowledge_base:manage_acl" not in security.permissions:
        raise AppError("SECURITY_PERMISSION_DENIED", "Permission denied", status_code=403)
    kb = await session.get(KnowledgeBase, knowledge_base_id)
    group = await session.get(SecurityPermissionGroup, payload.group_id)
    if kb is None or kb.tenant_id != security.tenant_id:
        raise AppError("KNOWLEDGE_BASE_NOT_FOUND", "Knowledge base not found", status_code=404)
    if group is None or group.tenant_id != security.tenant_id:
        raise AppError("SECURITY_GROUP_NOT_FOUND", "Permission group not found", status_code=404)
    existing = (await session.execute(select(KnowledgeBaseACL).where(KnowledgeBaseACL.tenant_id == security.tenant_id, KnowledgeBaseACL.knowledge_base_id == knowledge_base_id, KnowledgeBaseACL.group_id == payload.group_id, KnowledgeBaseACL.action == payload.action))).scalar_one_or_none()
    if existing:
        existing.effect = payload.effect
        existing.enabled = True
        item = existing
    else:
        item = KnowledgeBaseACL(tenant_id=security.tenant_id, knowledge_base_id=knowledge_base_id, group_id=payload.group_id, action=payload.action, effect=payload.effect, created_by=security.user_id)
        session.add(item)
    tenant = await session.get(SecurityTenant, security.tenant_id)
    if tenant is not None:
        tenant.policy_version += 1
    await SecurityAuditService(session).append(context=security, action="knowledge_base.acl.upsert", resource_type="knowledge_base", resource_id=str(knowledge_base_id), decision="allow", risk_level="high", reason_code="KB_ACL_UPDATED", event_data={"group_id": str(payload.group_id), "action": payload.action, "effect": payload.effect})
    await session.commit()
    await session.refresh(item)
    return success({"id": str(item.id), "group_id": str(item.group_id), "action": item.action, "effect": item.effect, "enabled": item.enabled})


@router.delete("/{knowledge_base_id}/acl/{acl_id}")
async def revoke_acl(
    knowledge_base_id: UUID,
    acl_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    if "knowledge_base:manage_acl" not in security.permissions:
        raise AppError("SECURITY_PERMISSION_DENIED", "Permission denied", status_code=403)
    result = await session.execute(delete(KnowledgeBaseACL).where(KnowledgeBaseACL.id == acl_id, KnowledgeBaseACL.knowledge_base_id == knowledge_base_id, KnowledgeBaseACL.tenant_id == security.tenant_id))
    tenant = await session.get(SecurityTenant, security.tenant_id)
    if tenant is not None:
        tenant.policy_version += 1
    await SecurityAuditService(session).append(context=security, action="knowledge_base.acl.delete", resource_type="knowledge_base", resource_id=str(knowledge_base_id), decision="allow", risk_level="high", reason_code="KB_ACL_REMOVED", event_data={"acl_id": str(acl_id)})
    await session.commit()
    if not result.rowcount:
        raise AppError("KNOWLEDGE_BASE_ACL_NOT_FOUND", "ACL entry not found", status_code=404)
    return success({"deleted": True, "acl_id": str(acl_id)})
