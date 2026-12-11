"""P2 组织架构、权限组、成员和组角色管理 API。"""

from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.response import success
from app.core.exceptions import AppError
from app.db.session import get_db_session
from app.models.security import (
    SecurityGroupMember,
    SecurityGroupRole,
    SecurityOrganizationUnit,
    SecurityPermissionGroup,
    SecurityRole,
    SecurityTenant,
)
from app.security.context import SecurityContext
from app.security.dependencies import get_authorized_security_context
from app.security.audit import SecurityAuditService

router = APIRouter(prefix="/security", tags=["security-groups"])


class OrganizationWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=255)
    unit_type: Literal["company", "division", "department", "team"] = "department"
    parent_id: UUID | None = None


class GroupWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=1000)
    group_type: Literal["organization", "function", "project"] = "function"
    organization_unit_id: UUID | None = None
    parent_group_id: UUID | None = None


class MemberWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=128)
    expires_at: datetime | None = None


class GroupRoleWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_code: str = Field(min_length=1, max_length=128)
    scope_type: Literal["tenant", "organization_unit", "group", "resource"] = "tenant"
    scope_id: str | None = Field(default=None, max_length=128)
    conditions: dict[str, Any] = Field(default_factory=dict)
    expires_at: datetime | None = None


def _require(security: SecurityContext, permission: str) -> None:
    if permission not in security.permissions:
        raise AppError("SECURITY_PERMISSION_DENIED", "Permission denied", status_code=403, details={"required_permission": permission})


async def _bump_policy_version(session: AsyncSession, tenant_id: str) -> None:
    tenant = await session.get(SecurityTenant, tenant_id)
    if tenant is not None:
        tenant.policy_version += 1


@router.get("/organization-units")
async def list_organization_units(
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    _require(security, "security.org.read")
    rows = (await session.execute(select(SecurityOrganizationUnit).where(SecurityOrganizationUnit.tenant_id == security.tenant_id).order_by(SecurityOrganizationUnit.path))).scalars().all()
    return success([{"id": str(row.id), "code": row.code, "name": row.name, "unit_type": row.unit_type, "parent_id": str(row.parent_id) if row.parent_id else None, "path": row.path, "level": row.level, "status": row.status} for row in rows])


@router.post("/organization-units", status_code=status.HTTP_201_CREATED)
async def create_organization_unit(
    payload: OrganizationWrite,
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    _require(security, "security.org.write")
    parent = None
    if payload.parent_id:
        parent = await session.get(SecurityOrganizationUnit, payload.parent_id)
        if parent is None or parent.tenant_id != security.tenant_id:
            raise AppError("SECURITY_ORG_NOT_FOUND", "Parent organization not found", status_code=404)
    path = f"{parent.path}/{payload.code}" if parent else f"/{payload.code}"
    item = SecurityOrganizationUnit(tenant_id=security.tenant_id, parent_id=payload.parent_id, code=payload.code.strip(), name=payload.name.strip(), unit_type=payload.unit_type, path=path, level=(parent.level + 1 if parent else 0))
    session.add(item)
    await _bump_policy_version(session, security.tenant_id)
    await SecurityAuditService(session).append(context=security, action="security.organization.create", resource_type="security_organization_unit", resource_id=str(item.id), decision="allow", risk_level="high", reason_code="ORG_CREATED", event_data={"code": item.code})
    await session.commit()
    await session.refresh(item)
    return success({"id": str(item.id), "code": item.code, "name": item.name, "unit_type": item.unit_type, "path": item.path, "level": item.level})


@router.get("/groups")
async def list_groups(
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    _require(security, "security.group.read")
    groups = (await session.execute(select(SecurityPermissionGroup).where(SecurityPermissionGroup.tenant_id == security.tenant_id).order_by(SecurityPermissionGroup.code))).scalars().all()
    return success([{"id": str(group.id), "code": group.code, "name": group.name, "description": group.description, "group_type": group.group_type, "organization_unit_id": str(group.organization_unit_id) if group.organization_unit_id else None, "status": group.status} for group in groups])


@router.post("/groups", status_code=status.HTTP_201_CREATED)
async def create_group(
    payload: GroupWrite,
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    _require(security, "security.group.write")
    item = SecurityPermissionGroup(tenant_id=security.tenant_id, code=payload.code.strip(), name=payload.name.strip(), description=payload.description, group_type=payload.group_type, organization_unit_id=payload.organization_unit_id, parent_group_id=payload.parent_group_id)
    session.add(item)
    await _bump_policy_version(session, security.tenant_id)
    await SecurityAuditService(session).append(context=security, action="security.group.create", resource_type="security_permission_group", resource_id=str(item.id), decision="allow", risk_level="high", reason_code="GROUP_CREATED", event_data={"code": item.code})
    await session.commit()
    await session.refresh(item)
    return success({"id": str(item.id), "code": item.code, "name": item.name, "group_type": item.group_type})


@router.post("/groups/{group_id}/members")
async def add_group_member(
    group_id: UUID,
    payload: MemberWrite,
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    _require(security, "security.group.write")
    group = await session.get(SecurityPermissionGroup, group_id)
    if group is None or group.tenant_id != security.tenant_id:
        raise AppError("SECURITY_GROUP_NOT_FOUND", "Permission group not found", status_code=404)
    item = await session.get(SecurityGroupMember, {"tenant_id": security.tenant_id, "group_id": group_id, "user_id": payload.user_id})
    if item is None:
        item = SecurityGroupMember(tenant_id=security.tenant_id, group_id=group_id, user_id=payload.user_id, status="active", expires_at=payload.expires_at)
        session.add(item)
    else:
        item.status = "active"
        item.expires_at = payload.expires_at
    await _bump_policy_version(session, security.tenant_id)
    await SecurityAuditService(session).append(context=security, action="security.group.member.upsert", resource_type="security_permission_group", resource_id=str(group_id), decision="allow", risk_level="high", reason_code="GROUP_MEMBER_UPDATED", event_data={"user_id": payload.user_id})
    await session.commit()
    return success({"tenant_id": security.tenant_id, "group_id": str(group_id), "user_id": payload.user_id, "status": "active", "expires_at": payload.expires_at.isoformat() if payload.expires_at else None})


@router.post("/groups/{group_id}/roles")
async def bind_group_role(
    group_id: UUID,
    payload: GroupRoleWrite,
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    _require(security, "security.group.write")
    group = await session.get(SecurityPermissionGroup, group_id)
    role = (await session.execute(select(SecurityRole).where(SecurityRole.code == payload.role_code, SecurityRole.enabled.is_(True), (SecurityRole.tenant_id == security.tenant_id) | (SecurityRole.tenant_id.is_(None))))).scalar_one_or_none()
    if group is None or group.tenant_id != security.tenant_id:
        raise AppError("SECURITY_GROUP_NOT_FOUND", "Permission group not found", status_code=404)
    if role is None:
        raise AppError("SECURITY_ROLE_NOT_FOUND", "Role not found", status_code=404)
    item = SecurityGroupRole(tenant_id=security.tenant_id, group_id=group_id, role_id=role.id, scope_type=payload.scope_type, scope_id=payload.scope_id, conditions=payload.conditions, expires_at=payload.expires_at)
    session.add(item)
    await _bump_policy_version(session, security.tenant_id)
    await SecurityAuditService(session).append(context=security, action="security.group.role.bind", resource_type="security_permission_group", resource_id=str(group_id), decision="allow", risk_level="critical", reason_code="GROUP_ROLE_BOUND", event_data={"role_code": role.code, "scope_type": item.scope_type})
    await session.commit()
    return success({"id": str(item.id), "group_id": str(group_id), "role_code": role.code, "scope_type": item.scope_type, "scope_id": item.scope_id})
