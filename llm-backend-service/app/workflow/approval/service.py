"""人工审批权限、参数白名单、乐观锁与审计事务。"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import json
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workflow import WorkflowApproval
from app.repositories.workflow_repository import WorkflowRepository
from app.workflow.core.enums import WorkflowApprovalStatus


class ApprovalDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class ApprovalAlreadyDecidedError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ApprovalPolicy:
    editable_fields: frozenset[str] = frozenset(
        {"risk_threshold", "operation_limit", "reason"}
    )


class WorkflowApprovalService:
    """复用 Workflow HITL，并为安全审批增加职责分离与参数绑定。"""

    def __init__(self, session: AsyncSession, policy: ApprovalPolicy | None = None) -> None:
        self.session = session
        self.repository = WorkflowRepository(session)
        self.policy = policy or ApprovalPolicy()

    async def request(
        self,
        *,
        workflow_id: UUID,
        execution_id: UUID | None,
        user_id: str,
        action_type: str,
        payload: dict[str, Any],
        tenant_id: str = "dev-tenant",
        required_permission: str | None = None,
        risk_level: str = "medium",
        allow_self_approval: bool = True,
        expires_in_seconds: int = 3600,
    ) -> WorkflowApproval:
        task = await self.repository.get_task_for_user(
            workflow_id, user_id, tenant_id
        )
        if task is None:
            raise LookupError("Workflow does not exist")
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        approval = await self.repository.create_approval(
            workflow_id=workflow_id,
            execution_id=execution_id,
            user_id=user_id,
            action_type=action_type,
            request_payload=payload,
            tenant_id=tenant_id,
            requester_id=user_id,
            operation_digest=hashlib.sha256(canonical.encode()).hexdigest(),
            required_permission=required_permission,
            risk_level=risk_level,
            allow_self_approval=allow_self_approval,
            expires_at=datetime.now(UTC) + timedelta(seconds=expires_in_seconds),
        )
        await self.session.commit()
        return approval

    async def decide(
        self,
        *,
        approval_id: UUID,
        user_id: str,
        expected_version: int,
        decision: ApprovalDecision,
        parameters: dict[str, Any],
        comment: str | None,
        approver_permissions: frozenset[str] = frozenset(),
        tenant_id: str | None = None,
    ) -> WorkflowApproval:
        existing = await self.repository.get_approval(approval_id)
        if existing is None:
            raise LookupError("Approval does not exist")
        if tenant_id is not None and existing.tenant_id != tenant_id:
            # 跨租户审批统一隐藏为不存在，避免确认目标 ID 是否有效。
            raise LookupError("Approval does not exist")
        if existing.expires_at is not None and existing.expires_at <= datetime.now(UTC):
            raise ApprovalAlreadyDecidedError("Approval has expired")
        if not existing.allow_self_approval and existing.requester_id == user_id:
            raise PermissionError("Requester cannot approve this operation")
        if existing.required_permission and existing.required_permission not in approver_permissions:
            raise PermissionError("Approver permission is missing")
        if user_id != existing.user_id and not existing.required_permission:
            # 旧审批没有委派审批权限，继续隐藏为不存在以保持原接口语义。
            raise LookupError("Approval does not exist")
        unknown = set(parameters) - self.policy.editable_fields
        if unknown:
            raise ValueError(f"Approval parameters are not editable: {sorted(unknown)}")
        status = (
            WorkflowApprovalStatus.APPROVED
            if decision == ApprovalDecision.APPROVE
            else WorkflowApprovalStatus.REJECTED
        )
        updated = await self.repository.decide_approval(
            approval_id=approval_id,
            user_id=existing.user_id,
            decided_by=user_id,
            expected_version=expected_version,
            status=status,
            decision_payload={"decision": decision.value, "parameters": parameters},
            comment=comment.strip() if comment else None,
            decided_at=datetime.now(UTC),
        )
        if updated is None:
            await self.session.rollback()
            existing = await self.repository.get_approval_for_user(approval_id, user_id)
            if existing is None:
                raise LookupError("Approval does not exist")
            raise ApprovalAlreadyDecidedError("Approval was already decided or version is stale")
        await self.session.commit()
        return updated
