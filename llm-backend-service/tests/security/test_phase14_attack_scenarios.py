"""Phase 14 关键攻击路径的端到端数据边界测试。"""

import pytest

from app.repositories.workflow_repository import WorkflowRepository
from app.workflow.approval import ApprovalDecision, WorkflowApprovalService
from app.workflow.persistence import WorkflowPersistenceService


@pytest.mark.asyncio
async def test_checkpoint_task_idor_is_hidden_across_tenants(db_session):
    """即使攻击者知道 workflow_id，相同 user_id 也不能跨 Tenant 读取任务。"""

    created = await WorkflowPersistenceService(db_session).create_task(
        user_id="same-user",
        tenant_id="tenant-a",
        workflow_type="secure",
        workflow_version="1.0",
        input_payload={},
        config_snapshot={},
        request_id="request-a",
        idempotency_key=None,
    )
    repository = WorkflowRepository(db_session)
    assert (
        await repository.get_task_for_user(
            created.task.id, "same-user", "tenant-a"
        )
        is not None
    )
    assert (
        await repository.get_task_for_user(
            created.task.id, "same-user", "tenant-b"
        )
        is None
    )


@pytest.mark.asyncio
async def test_approval_cannot_be_decided_from_another_tenant(db_session):
    created = await WorkflowPersistenceService(db_session).create_task(
        user_id="requester",
        tenant_id="tenant-a",
        workflow_type="secure",
        workflow_version="1.0",
        input_payload={},
        config_snapshot={},
        request_id="request-a",
        idempotency_key=None,
    )
    service = WorkflowApprovalService(db_session)
    approval = await service.request(
        workflow_id=created.task.id,
        execution_id=None,
        user_id="requester",
        tenant_id="tenant-a",
        action_type="delete_data",
        payload={"resource_id": "result-a"},
        required_permission="security.approval.approve",
        risk_level="critical",
        allow_self_approval=False,
    )

    with pytest.raises(LookupError, match="does not exist"):
        await service.decide(
            approval_id=approval.id,
            user_id="tenant-b-approver",
            tenant_id="tenant-b",
            expected_version=1,
            decision=ApprovalDecision.APPROVE,
            parameters={},
            comment=None,
            approver_permissions=frozenset({"security.approval.approve"}),
        )
