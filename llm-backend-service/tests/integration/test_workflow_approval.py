"""Phase 12.9 审批持久化与 interrupt 恢复测试。"""

from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.workflow.approval import (
    ApprovalAlreadyDecidedError,
    ApprovalDecision,
    WorkflowApprovalService,
)
from app.workflow.examples.approval import build_approval_graph
from app.workflow.persistence import WorkflowPersistenceService


@pytest.mark.asyncio
async def test_approval_permission_whitelist_and_duplicate_protection(db_session) -> None:
    created = await WorkflowPersistenceService(db_session).create_task(
        user_id="owner",
        workflow_type="approval_flow",
        workflow_version="1.0",
        input_payload={"amount": 100},
        config_snapshot={},
        request_id="request-1",
        idempotency_key="approval-1",
    )
    service = WorkflowApprovalService(db_session)
    approval = await service.request(
        workflow_id=created.task.id,
        execution_id=None,
        user_id="owner",
        action_type="release_payment",
        payload={"amount": 100},
    )
    approval_id = approval.id
    with pytest.raises(LookupError):
        await service.decide(
            approval_id=approval_id,
            user_id="other",
            expected_version=1,
            decision=ApprovalDecision.APPROVE,
            parameters={},
            comment=None,
        )
    with pytest.raises(ValueError):
        await service.decide(
            approval_id=approval_id,
            user_id="owner",
            expected_version=1,
            decision=ApprovalDecision.APPROVE,
            parameters={"dangerous_field": True},
            comment=None,
        )
    decided = await service.decide(
        approval_id=approval_id,
        user_id="owner",
        expected_version=1,
        decision=ApprovalDecision.APPROVE,
        parameters={"operation_limit": 100},
        comment="同意",
    )
    assert decided.status == "approved"
    assert decided.decided_by == "owner"
    with pytest.raises(ApprovalAlreadyDecidedError):
        await service.decide(
            approval_id=approval_id,
            user_id="owner",
            expected_version=1,
            decision=ApprovalDecision.REJECT,
            parameters={},
            comment=None,
        )


@pytest.mark.asyncio
async def test_interrupt_checkpoint_and_command_resume() -> None:
    graph = build_approval_graph().compile(checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": str(uuid4())}}
    interrupted = await graph.ainvoke({"amount": 88}, config=config)
    assert "__interrupt__" in interrupted
    resumed = await graph.ainvoke(
        Command(resume={"decision": "approve"}), config=config
    )
    assert resumed["result"] == {"approved": True, "amount": 88}
    assert resumed["prepared_count"] == 1
