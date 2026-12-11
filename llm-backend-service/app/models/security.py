"""Phase 14 租户、RBAC/ABAC、安全审计与事件模型。"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, utc_now

_JSON = JSON().with_variant(JSONB, "postgresql")


class SecurityTenant(TimestampMixin, Base):
    __tablename__ = "security_tenant"
    __table_args__ = (
        CheckConstraint("policy_version >= 1", name="ck_security_tenant_policy_version"),
        CheckConstraint("status IN ('active','suspended')", name="ck_security_tenant_status"),
    )

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(),
        onupdate=func.now(), nullable=False,
    )


class SecurityTenantMembership(TimestampMixin, Base):
    __tablename__ = "security_tenant_membership"
    __table_args__ = (
        CheckConstraint("status IN ('active','suspended')", name="ck_security_membership_status"),
        Index("ix_security_membership_user", "user_id", "status"),
    )

    tenant_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("security_tenant.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    department_ids: Mapped[list[str]] = mapped_column(_JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")


class SecurityOrganizationUnit(TimestampMixin, Base):
    """租户内的组织树节点，如公司、事业部、部门和小组。"""

    __tablename__ = "security_organization_unit"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_security_org_unit_tenant_code"),
        CheckConstraint(
            "unit_type IN ('company','division','department','team')",
            name="ck_security_org_unit_type",
        ),
        CheckConstraint("status IN ('active','suspended')", name="ck_security_org_unit_status"),
        CheckConstraint("level >= 0", name="ck_security_org_unit_level"),
        Index("ix_security_org_unit_parent", "tenant_id", "parent_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("security_tenant.id", ondelete="CASCADE"), nullable=False
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("security_organization_unit.id", ondelete="SET NULL"), nullable=True
    )
    code: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    unit_type: Mapped[str] = mapped_column(String(32), nullable=False, default="department")
    path: Mapped[str] = mapped_column(String(2000), nullable=False, default="/")
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(),
        onupdate=func.now(), nullable=False,
    )


class SecurityUserOrganization(TimestampMixin, Base):
    """用户与组织节点的归属关系；一个用户可属于多个组织。"""

    __tablename__ = "security_user_organization"
    __table_args__ = (
        CheckConstraint("status IN ('active','suspended')", name="ck_security_user_org_status"),
        Index("ix_security_user_org_subject", "tenant_id", "user_id", "status"),
        Index("ix_security_user_org_unit", "tenant_id", "organization_unit_id", "status"),
    )

    tenant_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("security_tenant.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    organization_unit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("security_organization_unit.id", ondelete="CASCADE"), primary_key=True
    )
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")


class SecurityPermissionGroup(TimestampMixin, Base):
    """权限组：用户通过加入权限组间接获得角色和资源范围。"""

    __tablename__ = "security_permission_group"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_security_group_tenant_code"),
        CheckConstraint(
            "group_type IN ('organization','function','project')",
            name="ck_security_group_type",
        ),
        CheckConstraint("status IN ('active','suspended')", name="ck_security_group_status"),
        Index("ix_security_group_tenant_status", "tenant_id", "status"),
        Index("ix_security_group_org_unit", "tenant_id", "organization_unit_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("security_tenant.id", ondelete="CASCADE"), nullable=False
    )
    organization_unit_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("security_organization_unit.id", ondelete="SET NULL"), nullable=True
    )
    parent_group_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("security_permission_group.id", ondelete="SET NULL"), nullable=True
    )
    code: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    group_type: Mapped[str] = mapped_column(String(32), nullable=False, default="function")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(),
        onupdate=func.now(), nullable=False,
    )


class SecurityGroupMember(TimestampMixin, Base):
    """权限组成员关系；支持成员状态和临时到期时间。"""

    __tablename__ = "security_group_member"
    __table_args__ = (
        CheckConstraint("status IN ('active','suspended')", name="ck_security_group_member_status"),
        Index("ix_security_group_member_user", "tenant_id", "user_id", "status"),
        Index("ix_security_group_member_group", "tenant_id", "group_id", "status"),
    )

    tenant_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("security_tenant.id", ondelete="CASCADE"), primary_key=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("security_permission_group.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SecurityGroupRole(TimestampMixin, Base):
    """权限组绑定角色，并为角色声明可作用的资源范围。"""

    __tablename__ = "security_group_role"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "group_id", "role_id", "scope_type", "scope_id",
            name="uq_security_group_role_scope",
        ),
        CheckConstraint(
            "scope_type IN ('tenant','organization_unit','group','resource')",
            name="ck_security_group_role_scope_type",
        ),
        Index("ix_security_group_role_group", "tenant_id", "group_id"),
        Index("ix_security_group_role_role", "tenant_id", "role_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("security_tenant.id", ondelete="CASCADE"), nullable=False
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("security_permission_group.id", ondelete="CASCADE"), nullable=False
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("security_role.id", ondelete="CASCADE"), nullable=False
    )
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False, default="tenant")
    scope_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    conditions: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False, default=dict)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SecurityRole(TimestampMixin, Base):
    __tablename__ = "security_role"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_security_role_tenant_code"),
        Index("ix_security_role_tenant", "tenant_id", "enabled"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("security_tenant.id", ondelete="CASCADE"), nullable=True
    )
    code: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class SecurityPermission(TimestampMixin, Base):
    __tablename__ = "security_permission"

    code: Mapped[str] = mapped_column(String(160), primary_key=True)
    description: Mapped[str] = mapped_column(String(1000), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="low")


class SecurityRolePermission(Base):
    __tablename__ = "security_role_permission"

    role_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("security_role.id", ondelete="CASCADE"), primary_key=True
    )
    permission_code: Mapped[str] = mapped_column(
        String(160), ForeignKey("security_permission.code", ondelete="CASCADE"), primary_key=True
    )


class SecurityUserRole(TimestampMixin, Base):
    __tablename__ = "security_user_role"
    __table_args__ = (Index("ix_security_user_role_subject", "tenant_id", "user_id"),)

    tenant_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("security_tenant.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    role_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("security_role.id", ondelete="CASCADE"), primary_key=True
    )


class SecurityResourceGrant(TimestampMixin, Base):
    __tablename__ = "security_resource_grant"
    __table_args__ = (
        CheckConstraint("effect IN ('allow','deny')", name="ck_security_grant_effect"),
        Index("ix_security_grant_resource", "tenant_id", "resource_type", "resource_id"),
        Index("ix_security_grant_subject", "tenant_id", "subject_type", "subject_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("security_tenant.id", ondelete="CASCADE"), nullable=False
    )
    subject_type: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(128), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(128), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    effect: Mapped[str] = mapped_column(String(16), nullable=False)
    conditions: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False, default=dict)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SecurityPolicy(TimestampMixin, Base):
    __tablename__ = "security_policy"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", "version", name="uq_security_policy_version"),
        Index("ix_security_policy_active", "tenant_id", "enabled", "priority"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("security_tenant.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    effect: Mapped[str] = mapped_column(String(32), nullable=False)
    actions: Mapped[list[str]] = mapped_column(_JSON, nullable=False, default=list)
    resource_types: Mapped[list[str]] = mapped_column(_JSON, nullable=False, default=list)
    conditions: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False, default=dict)


class SecurityPolicyHistory(TimestampMixin, Base):
    __tablename__ = "security_policy_history"
    __table_args__ = (Index("ix_security_policy_history", "policy_id", "version"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    policy_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("security_policy.id", ondelete="CASCADE"), nullable=False
    )
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    changed_by: Mapped[str] = mapped_column(String(128), nullable=False)
    snapshot: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False)


class SecurityAuditLog(TimestampMixin, Base):
    """只通过 SecurityAuditService 追加，不提供业务更新接口。"""

    __tablename__ = "security_audit_log"
    __table_args__ = (
        Index("ix_security_audit_tenant_created", "tenant_id", "created_at", "id"),
        Index("ix_security_audit_user_created", "user_id", "created_at", "id"),
        Index("ix_security_audit_trace", "trace_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False)
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    trace_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    session_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    tool_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    policy_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(128), nullable=False)
    event_data: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False, default=dict)
    previous_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class SecurityEvent(TimestampMixin, Base):
    __tablename__ = "security_event"
    __table_args__ = (
        Index("ix_security_event_tenant_status", "tenant_id", "status", "created_at"),
        Index("ix_security_event_request", "request_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False)
    user_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")
    summary: Mapped[str] = mapped_column(String(1000), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False, default=dict)
