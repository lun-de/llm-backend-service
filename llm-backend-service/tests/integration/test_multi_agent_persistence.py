"""Phase 13 持久化、委派、消息关联、幂等和用户隔离测试。"""

from uuid import uuid4

import pytest

from app.multi_agent.communication import AgentMessageRouter
from app.multi_agent.core import AgentMessageType, CollaborationStatus
from app.repositories.multi_agent_repository import MultiAgentRepository
from app.multi_agent.registry import AgentSchemaRegistry
from pydantic import BaseModel


class _Payload(BaseModel):
    objective: str | None = None


def _schemas() -> AgentSchemaRegistry:
    schemas = AgentSchemaRegistry()
    schemas.register("input", _Payload)
    schemas.register("progress", _Payload)
    return schemas


@pytest.mark.asyncio
async def test_collaboration_task_dependency_execution_and_message(db_session) -> None:
    repository = MultiAgentRepository(db_session)
    collaboration = await repository.create_collaboration(
        user_id="owner",
        status=CollaborationStatus.QUEUED.value,
        goal="核对账单",
        input_payload={},
        policy_snapshot={},
        agent_snapshots=[],
        request_hash="a" * 64,
    )
    parent = await repository.create_task(
        collaboration_id=collaboration.id,
        task_key="parent",
        title="parent",
        objective="parent",
        capability="analysis",
        status="assigned",
        input_schema="input",
        output_schema="output",
        input_payload={},
        idempotency_key="parent-key",
        input_hash="b" * 64,
    )
    child = await repository.create_task(
        collaboration_id=collaboration.id,
        parent_task_id=parent.id,
        task_key="child",
        title="child",
        objective="child",
        capability="review",
        status="pending",
        input_schema="input",
        output_schema="output",
        input_payload={},
        idempotency_key="child-key",
        input_hash="c" * 64,
    )
    await repository.add_dependency(child.id, parent.id)
    execution = await repository.create_execution(
        task_id=parent.id,
        agent_id="agent",
        agent_version="1.0",
        status="running",
        request_id="request",
    )
    message = await AgentMessageRouter(repository, _schemas()).send(
        collaboration_id=collaboration.id,
        task_id=parent.id,
        source_agent="supervisor",
        target_agent="agent",
        message_type=AgentMessageType.TASK_ASSIGNED,
        payload_schema="input",
        payload={"objective": "parent"},
        correlation_id=str(parent.id),
    )
    await db_session.commit()

    assert await repository.dependency_ids(child.id) == [parent.id]
    assert execution.attempt == 1
    assert message.sequence == 1
    assert (await repository.get_collaboration_for_user(collaboration.id, "other")) is None
    assert await repository.find_task_by_idempotency(collaboration.id, "parent-key") is not None


@pytest.mark.asyncio
async def test_message_router_rejects_task_from_another_collaboration(db_session) -> None:
    repository = MultiAgentRepository(db_session)
    first = await repository.create_collaboration(user_id="u", status="queued", goal="a", input_payload={}, policy_snapshot={}, agent_snapshots=[], request_hash="a" * 64)
    second = await repository.create_collaboration(user_id="u", status="queued", goal="b", input_payload={}, policy_snapshot={}, agent_snapshots=[], request_hash="b" * 64)
    task = await repository.create_task(collaboration_id=first.id, task_key="a", title="a", objective="a", capability="analysis", status="pending", input_schema="i", output_schema="o", input_payload={}, idempotency_key="a", input_hash="a" * 64)
    with pytest.raises(ValueError, match="belong"):
        await AgentMessageRouter(repository, _schemas()).send(
            collaboration_id=second.id,
            task_id=task.id,
            source_agent="a",
            target_agent="b",
            message_type=AgentMessageType.TASK_PROGRESS,
            payload_schema="progress",
            payload={},
            correlation_id=str(uuid4()),
        )
