"""Phase 14 Security Context、策略、授权、审批、审计与扫描 API。"""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.response import success
from app.core.exceptions import AppError
from app.db.session import get_db_session
from app.models.security import (
    SecurityEvent,
    SecurityPermission,
    SecurityPolicy,
    SecurityPolicyHistory,
    SecurityTenant,
)
from app.models.workflow import WorkflowApproval
from app.security.audit import SecurityAuditService
from app.security.context import SecurityContext
from app.security.dependencies import get_authorized_security_context as get_security_context
from app.security.policy import (
    ResourceDescriptor,
    RiskLevel,
    SecurityPolicyEngine,
)
from app.security.sensitive import SensitiveDataScanner

router = APIRouter(prefix="/security", tags=["security"])


class AuthorizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str = Field(min_length=1, max_length=64)
    resource_type: str = Field(min_length=1, max_length=64)
    resource_id: str | None = Field(default=None, max_length=128)
    required_permission: str = Field(min_length=1, max_length=160)
    department_id: str | None = Field(default=None, max_length=128)
    classification: str = Field(default="internal", max_length=64)
    risk_level: RiskLevel = RiskLevel.LOW
    requires_approval: bool = False


class PolicyWriteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=128)
    priority: int = Field(default=100, ge=0, le=100_000)
    enabled: bool = True
    effect: Literal["allow", "deny", "require_approval"]
    actions: list[str] = Field(default_factory=list, max_length=100)
    resource_types: list[str] = Field(default_factory=list, max_length=100)
    conditions: dict[str, Any] = Field(default_factory=dict)


class SensitiveScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(max_length=100_000)


def _require_permission(context: SecurityContext, permission: str) -> None:
    if permission not in context.permissions:
        raise AppError(
            "SECURITY_PERMISSION_DENIED",
            "Permission denied",
            status_code=403,
            details={"required_permission": permission},
        )


def _policy_view(item: SecurityPolicy) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "tenant_id": item.tenant_id,
        "code": item.code,
        "version": item.version,
        "priority": item.priority,
        "enabled": item.enabled,
        "effect": item.effect,
        "actions": item.actions,
        "resource_types": item.resource_types,
        "conditions": item.conditions,
        "created_at": item.created_at.isoformat(),
    }


@router.get("/me")
async def get_me(
    security: Annotated[SecurityContext, Depends(get_security_context)],
) -> dict:
    """只返回已验证身份与后端授权快照，不返回原始 Token。"""

    return success(security.model_dump(mode="json"))


@router.get("/permissions")
async def get_permissions(
    security: Annotated[SecurityContext, Depends(get_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    rows = list(
        (
            await session.execute(
                select(SecurityPermission)
                .where(SecurityPermission.code.in_(security.permissions))
                .order_by(SecurityPermission.code)
            )
        ).scalars()
    )
    return success(
        {
            "roles": sorted(security.roles),
            "permissions": [
                {
                    "code": item.code,
                    "description": item.description,
                    "resource_type": item.resource_type,
                    "action": item.action,
                    "risk_level": item.risk_level,
                }
                for item in rows
            ],
            "policy_version": security.policy_version,
        }
    )


@router.post("/authorize")
async def authorize(
    payload: AuthorizeRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    """仅检查当前认证主体；调用方不能代替其他用户或指定其他 Tenant。"""

    decision = SecurityPolicyEngine().authorize(
        context=security,
        action=payload.action,
        resource=ResourceDescriptor(
            resource_type=payload.resource_type,
            resource_id=payload.resource_id,
            tenant_id=security.tenant_id,
            department_id=payload.department_id,
            classification=payload.classification,
        ),
        required_permission=payload.required_permission,
        risk_level=payload.risk_level,
        requires_approval=payload.requires_approval,
    )
    await SecurityAuditService(session).append(
        context=security,
        action=payload.action,
        resource_type=payload.resource_type,
        resource_id=payload.resource_id,
        decision=decision.effect.value,
        risk_level=decision.risk_level.value,
        reason_code=decision.reason_code,
        policy_id=decision.policy_id,
        event_data={"matched_rules": list(decision.matched_rules)},
    )
    await session.commit()
    if request.app.state.settings.metrics_enabled:
        request.app.state.metrics.security_decision(
            decision=decision.effect.value,
            risk_level=decision.risk_level.value,
            reason=decision.reason_code,
        )
    return success(decision.model_dump(mode="json"))


@router.get("/policies")
async def list_policies(
    security: Annotated[SecurityContext, Depends(get_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    _require_permission(security, "security.policy.read")
    rows = list(
        (
            await session.execute(
                select(SecurityPolicy)
                .where(SecurityPolicy.tenant_id == security.tenant_id)
                .order_by(SecurityPolicy.priority, SecurityPolicy.code)
            )
        ).scalars()
    )
    return success([_policy_view(item) for item in rows])


@router.post("/policies", status_code=status.HTTP_201_CREATED)
async def create_policy(
    payload: PolicyWriteRequest,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    _require_permission(security, "security.policy.write")
    item = SecurityPolicy(
        tenant_id=security.tenant_id,
        code=payload.code,
        version=1,
        priority=payload.priority,
        enabled=payload.enabled,
        effect=payload.effect,
        actions=payload.actions,
        resource_types=payload.resource_types,
        conditions=payload.conditions,
    )
    session.add(item)
    await session.flush()
    session.add(
        SecurityPolicyHistory(
            policy_id=item.id,
            tenant_id=security.tenant_id,
            version=1,
            changed_by=security.user_id,
            snapshot=_policy_view(item),
        )
    )
    await session.execute(
        update(SecurityTenant)
        .where(SecurityTenant.id == security.tenant_id)
        .values(policy_version=SecurityTenant.policy_version + 1)
    )
    await SecurityAuditService(session).append(
        context=security,
        action="security.policy.create",
        resource_type="security_policy",
        resource_id=str(item.id),
        decision="allow",
        risk_level="high",
        reason_code="POLICY_CREATED",
        event_data={"code": item.code, "version": item.version},
    )
    await session.commit()
    return success(_policy_view(item))


@router.put("/policies/{policy_id}")
async def update_policy(
    policy_id: UUID,
    payload: PolicyWriteRequest,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict:
    _require_permission(security, "security.policy.write")
    item = (
        await session.execute(
            select(SecurityPolicy).where(
                SecurityPolicy.id == policy_id,
                SecurityPolicy.tenant_id == security.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if item is None:
        raise AppError("SECURITY_POLICY_NOT_FOUND", "Policy not found", status_code=404)
    item.code = payload.code
    item.version += 1
    item.priority = payload.priority
    item.enabled = payload.enabled
    item.effect = payload.effect
    item.actions = payload.actions
    item.resource_types = payload.resource_types
    item.conditions = payload.conditions
    await session.flush()
    session.add(
        SecurityPolicyHistory(
            policy_id=item.id,
            tenant_id=security.tenant_id,
            version=item.version,
            changed_by=security.user_id,
            snapshot=_policy_view(item),
        )
    )
    await session.execute(
        update(SecurityTenant)
        .where(SecurityTenant.id == security.tenant_id)
        .values(policy_version=SecurityTenant.policy_version + 1)
    )
    await SecurityAuditService(session).append(
        context=security,
        action="security.policy.update",
        resource_type="security_policy",
        resource_id=str(item.id),
        decision="allow",
        risk_level="high",
        reason_code="POLICY_UPDATED",
        event_data={"code": item.code, "version": item.version},
    )
    await session.commit()
    return success(_policy_view(item))


@router.get("/approvals")
async def list_security_approvals(
    security: Annotated[SecurityContext, Depends(get_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    approval_status: str | None = None,
) -> dict:
    _require_permission(security, "security.approval.read")
    statement = select(WorkflowApproval).where(
        WorkflowApproval.tenant_id == security.tenant_id
    )
    if approval_status:
        statement = statement.where(WorkflowApproval.status == approval_status)
    rows = list(
        (
            await session.execute(
                statement.order_by(WorkflowApproval.created_at.desc()).limit(200)
            )
        ).scalars()
    )
    return success(
        [
            {
                "id": str(item.id),
                "workflow_id": str(item.workflow_id),
                "status": item.status,
                "action_type": item.action_type,
                "requester_id": item.requester_id,
                "decided_by": item.decided_by,
                "risk_level": item.risk_level,
                "expires_at": item.expires_at.isoformat() if item.expires_at else None,
            }
            for item in rows
        ]
    )


@router.get("/audits")
async def list_audits(
    security: Annotated[SecurityContext, Depends(get_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    user_id: str | None = None,
    trace_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    _require_permission(security, "security.audit.read")
    service = SecurityAuditService(session)
    rows = await service.list_for_tenant(
        security.tenant_id,
        user_id=user_id,
        trace_id=trace_id,
        limit=limit,
        offset=offset,
    )
    return success(
        {
            "chain_valid": await service.verify_chain(security.tenant_id),
            "items": [
                {
                    "id": str(item.id),
                    "request_id": item.request_id,
                    "trace_id": item.trace_id,
                    "user_id": item.user_id,
                    "action": item.action,
                    "resource_type": item.resource_type,
                    "resource_id": item.resource_id,
                    "decision": item.decision,
                    "risk_level": item.risk_level,
                    "reason_code": item.reason_code,
                    "event_data": item.event_data,
                    "previous_hash": item.previous_hash,
                    "event_hash": item.event_hash,
                    "created_at": item.created_at.isoformat(),
                }
                for item in rows
            ],
        }
    )


@router.get("/events")
async def list_security_events(
    security: Annotated[SecurityContext, Depends(get_security_context)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    event_status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict:
    _require_permission(security, "security.event.read")
    statement = select(SecurityEvent).where(
        SecurityEvent.tenant_id == security.tenant_id
    )
    if event_status:
        statement = statement.where(SecurityEvent.status == event_status)
    rows = list(
        (
            await session.execute(
                statement.order_by(SecurityEvent.created_at.desc()).limit(limit)
            )
        ).scalars()
    )
    return success(
        [
            {
                "id": str(item.id),
                "request_id": item.request_id,
                "user_id": item.user_id,
                "event_type": item.event_type,
                "severity": item.severity,
                "status": item.status,
                "summary": item.summary,
                "details": item.details,
                "created_at": item.created_at.isoformat(),
            }
            for item in rows
        ]
    )


@router.post("/scan")
async def scan_sensitive_data(
    payload: SensitiveScanRequest,
    security: Annotated[SecurityContext, Depends(get_security_context)],
) -> dict:
    del security  # 依赖仍强制请求先完成认证。
    result = SensitiveDataScanner().scan(payload.text)
    return success(result.model_dump(mode="json"))
