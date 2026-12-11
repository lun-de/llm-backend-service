"""Phase 12.6 Workflow 持久化、隔离、幂等和状态机测试。"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.repositories.workflow_repository import WorkflowRepository
from app.workflow.core.enums import (
    WorkflowEventType,
    WorkflowExecutionTrigger,
    WorkflowStatus,
)
from app.workflow.core.lifecycle import InvalidWorkflowTransition
from app.workflow.persistence import (
    StaleWorkflowVersionError,
    WorkflowIdempotencyConflict,
    WorkflowPersistenceService,
)


async def _create(service, *, user_id="user-a", key="key-1", amount=10):
    return await service.create_task(
        user_id=user_id,
        workflow_type="reconciliation",
        workflow_version="1.0",
        input_payload={"amount": amount},
        config_snapshot={"max_fanout": 4},
        request_id="request-create",
        idempotency_key=key,
    )


@pytest.mark.asyncio
async def test_create_is_idempotent_and_detects_payload_conflict(db_session) -> None:
    service = WorkflowPersistenceService(db_session)
    first = await _create(service)
    second = await _create(service)

    assert first.created is True
    assert second.created is False
    assert second.task.id == first.task.id
    assert first.task.thread_id == str(first.task.id)

    with pytest.raises(WorkflowIdempotencyConflict):
        await _create(service, amount=11)


@pytest.mark.asyncio
async def test_task_and_events_are_user_isolated(db_session) -> None:
    service = WorkflowPersistenceService(db_session)
    created = await _create(service)
    repository = WorkflowRepository(db_session)

    assert await repository.get_task_for_user(created.task.id, "user-a") is not None
    assert await repository.get_task_for_user(created.task.id, "user-b") is None
    own_events = await repository.list_events_for_user(
        workflow_id=created.task.id,
        user_id="user-a",
        after_sequence=0,
        limit=10,
    )
    other_events = await repository.list_events_for_user(
        workflow_id=created.task.id,
        user_id="user-b",
        after_sequence=0,
        limit=10,
    )
    assert [event.sequence for event in own_events] == [1]
    assert other_events == []


@pytest.mark.asyncio
async def test_transition_uses_optimistic_lock_and_terminal_is_immutable(db_session) -> None:
    service = WorkflowPersistenceService(db_session)
    created = await _create(service)
    workflow_id = created.task.id
    running = await service.transition(
        workflow_id=workflow_id,
        user_id="user-a",
        expected_version=1,
        target=WorkflowStatus.RUNNING,
    )
    assert running is not None
    assert running.status == WorkflowStatus.RUNNING.value
    assert running.row_version == 2

    with pytest.raises(StaleWorkflowVersionError):
        await service.transition(
            workflow_id=workflow_id,
            user_id="user-a",
            expected_version=1,
            target=WorkflowStatus.COMPLETED,
        )

    completed = await service.transition(
        workflow_id=workflow_id,
        user_id="user-a",
        expected_version=2,
        target=WorkflowStatus.COMPLETED,
        values={"result_payload": {"ok": True}},
    )
    assert completed is not None and completed.completed_at is not None
    with pytest.raises(InvalidWorkflowTransition):
        await service.transition(
            workflow_id=workflow_id,
            user_id="user-a",
            expected_version=3,
            target=WorkflowStatus.RUNNING,
        )


@pytest.mark.asyncio
async def test_events_have_monotonic_sequence_and_cursor(db_session) -> None:
    service = WorkflowPersistenceService(db_session)
    created = await _create(service)
    await service.append_event(
        workflow_id=created.task.id,
        event_type=WorkflowEventType.WORKFLOW_STARTED,
        request_id="request-run",
        summary="started",
    )
    await service.append_event(
        workflow_id=created.task.id,
        event_type=WorkflowEventType.NODE_STARTED,
        request_id="request-run",
        summary="node",
        node_name="collect",
    )
    events = await service.repository.list_events_for_user(
        workflow_id=created.task.id,
        user_id="user-a",
        after_sequence=1,
        limit=10,
    )
    assert [event.sequence for event in events] == [2, 3]


@pytest.mark.asyncio
async def test_execution_and_node_idempotency_records(db_session) -> None:
    service = WorkflowPersistenceService(db_session)
    created = await _create(service)
    repository = service.repository
    execution = await repository.create_execution(
        workflow_id=created.task.id,
        request_id="request-run",
        trigger=WorkflowExecutionTrigger.START,
    )
    node = await repository.create_node_execution(
        workflow_id=created.task.id,
        execution_id=execution.id,
        node_name="external_write",
        attempt_number=1,
        input_hash="a" * 64,
        idempotency_key=f"{created.task.id}:external_write",
    )
    await db_session.commit()
    found = await repository.get_node_by_idempotency(node.idempotency_key)
    assert found is not None and found.id == node.id


@pytest.mark.asyncio
async def test_claim_lease_heartbeat_and_release(db_session) -> None:
    service = WorkflowPersistenceService(db_session)
    created = await _create(service)
    repository = WorkflowRepository(db_session)
    now = datetime.now(UTC)

    claimed = await repository.claim_next(
        worker_id="worker-a",
        now=now,
        lease_expires_at=now + timedelta(seconds=60),
    )
    await db_session.commit()
    assert claimed is not None
    assert claimed.id == created.task.id
    assert claimed.status == WorkflowStatus.RUNNING.value
    assert claimed.lease_owner == "worker-a"

    assert await repository.renew_lease(
        workflow_id=claimed.id,
        worker_id="worker-a",
        now=now + timedelta(seconds=5),
        lease_expires_at=now + timedelta(seconds=65),
    )
    assert not await repository.renew_lease(
        workflow_id=claimed.id,
        worker_id="worker-b",
        now=now,
        lease_expires_at=now + timedelta(seconds=60),
    )
    assert await repository.release_lease(
        workflow_id=claimed.id, worker_id="worker-a"
    )
    await db_session.commit()
