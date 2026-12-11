"""Phase 14.8 Checkpoint Namespace 与安全审批测试。"""

import pytest

from app.workflow.approval import ApprovalDecision, WorkflowApprovalService
from app.workflow.engine.engine import WorkflowEngine
from app.workflow.persistence import WorkflowPersistenceService


def test_checkpoint_config_is_namespaced_by_tenant() -> None:
    engine = object.__new__(WorkflowEngine)
    engine.recursion_limit = 100
    config = engine._config(
        thread_id="workflow-1", name="test", version="1.0", tenant_id="tenant-a"
    )
    assert config["configurable"]["checkpoint_ns"] == "tenant:tenant-a"


@pytest.mark.asyncio
async def test_security_approval_separates_requester_and_approver(db_session) -> None:
    task = await WorkflowPersistenceService(db_session).create_task(
        user_id="requester", tenant_id="tenant-a", workflow_type="secure",
        workflow_version="1.0", input_payload={}, config_snapshot={},
        request_id="r1", idempotency_key=None,
    )
    service = WorkflowApprovalService(db_session)
    approval = await service.request(
        workflow_id=task.task.id, execution_id=None, user_id="requester",
        tenant_id="tenant-a", action_type="delete_data", payload={"id": "x"},
        required_permission="security.approval.approve", risk_level="critical",
        allow_self_approval=False,
    )
    with pytest.raises(PermissionError, match="Requester"):
        await service.decide(
            approval_id=approval.id, user_id="requester", expected_version=1,
            decision=ApprovalDecision.APPROVE, parameters={}, comment=None,
            approver_permissions=frozenset({"security.approval.approve"}),
        )
    decided = await service.decide(
        approval_id=approval.id, user_id="approver", expected_version=1,
        decision=ApprovalDecision.APPROVE, parameters={}, comment="approved",
        approver_permissions=frozenset({"security.approval.approve"}),
    )
    assert decided.decided_by == "approver"
    assert len(decided.operation_digest) == 64
