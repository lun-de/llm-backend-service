"""Phase 10.10 Agent State 数据库持久化、隔离与恢复门禁测试。"""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import (
    AgentExecutor,
    AgentRuntime,
    AgentContext,
    AgentEvent,
    AgentEventType,
    AgentMessage,
    AgentMessageKind,
    AgentPersistenceError,
    AgentState,
    AgentStateMachine,
    AgentStatePersistenceService,
    AgentStateTooLargeError,
    AgentStatus,
    AgentUsage,
    StaleAgentStateError,
    UnsafeAgentResumeError,
)
from app.llm.types import GenerationRequest, LLMResponse, TokenUsage
from app.tools.executor import ToolExecutor
from app.tools.registry import ToolRegistry


def running_state(*, user_id: str = "user-a") -> AgentState:
    now = datetime.now(UTC)
    state = AgentStateMachine.create(
        AgentContext(user_id=user_id, original_input="分析订单执行情况"),
        task_id=uuid4(),
        now=now,
    )
    return AgentStateMachine.start(state, request_id="request-1", now=now)


class FinalAnswerRouter:
    def select_model(self, *, scenario="default", requested_model=None) -> str:
        return requested_model or "qwen3:8b"

    async def generate(self, request: GenerationRequest, **kwargs) -> LLMResponse:
        return LLMResponse(
            text="持久化 Runtime 已完成",
            model="qwen3:8b",
            provider_response_id="response-1",
            provider_request_id=None,
            usage=TokenUsage(3, 2, 5),
        )


async def test_persist_incremental_state_events_and_reload(
    db_session: AsyncSession,
) -> None:
    service = AgentStatePersistenceService(db_session)
    state = running_state()

    task = await service.persist(state)
    assert task.status == "running"
    assert task.resume_allowed is False

    state = AgentStateMachine.record_thinking(
        state,
        request_id="request-1",
        summary="正在检查订单状态",
    )
    state = AgentStateMachine.record_model_step(
        state,
        request_id="request-1",
        usage=AgentUsage(input_tokens=4, output_tokens=2, total_tokens=6),
    )
    state = AgentStateMachine.complete(
        state,
        request_id="request-1",
        final_answer="订单状态检查完成",
    )
    await service.persist(state)
    # 相同终态可以幂等重放保存，不重复插入事件。
    await service.persist(state)

    loaded = await service.get_state(state.task_id, "user-a")
    assert loaded == state
    assert loaded is not None
    assert loaded.execution_status is AgentStatus.COMPLETED
    assert loaded.aggregate_usage.total_tokens == 6
    assert len(await service.list_events(state.task_id, "user-a")) == 4
    assert [
        item.sequence
        for item in await service.list_events(
            state.task_id, "user-a", after_sequence=2
        )
    ] == [3, 4]


async def test_runtime_state_sink_persists_running_and_terminal_snapshots(
    db_session: AsyncSession,
) -> None:
    service = AgentStatePersistenceService(db_session)
    registry = ToolRegistry()
    router = FinalAnswerRouter()
    runtime = AgentRuntime(
        executor=AgentExecutor(
            router=router,  # type: ignore[arg-type]
            registry=registry,
            tool_executor=ToolExecutor(registry),
        )
    )

    result = await runtime.run(
        context=AgentContext(user_id="user-a", original_input="执行持久化任务"),
        request_id="runtime-request",
        state_sink=service.persist,
    )

    assert result.status is AgentStatus.COMPLETED
    loaded = await service.get_state(result.task_id, "user-a")
    assert loaded is not None
    assert loaded.execution_status is AgentStatus.COMPLETED
    assert loaded.final_answer == "持久化 Runtime 已完成"
    assert loaded.aggregate_usage.total_tokens == 5
    assert [event.type for event in loaded.execution_events] == [
        AgentEventType.AGENT_STARTED,
        AgentEventType.AGENT_THINKING,
        AgentEventType.AGENT_STEP_COMPLETED,
        AgentEventType.AGENT_COMPLETED,
    ]


async def test_task_and_events_are_strictly_isolated_by_owner(
    db_session: AsyncSession,
) -> None:
    service = AgentStatePersistenceService(db_session)
    state = running_state(user_id="owner")
    await service.persist(state)

    assert await service.get_task(state.task_id, "other-user") is None
    assert await service.get_state(state.task_id, "other-user") is None
    assert await service.list_events(state.task_id, "other-user") == []
    assert await service.get_task(state.task_id, "owner") is not None


async def test_running_task_can_be_cancelled_and_terminal_task_is_immutable(
    db_session: AsyncSession,
) -> None:
    service = AgentStatePersistenceService(db_session)
    state = running_state()
    await service.persist(state)

    cancelled = await service.cancel(
        state.task_id,
        "user-a",
        request_id="cancel-request",
    )
    assert cancelled is not None
    assert cancelled.execution_status is AgentStatus.CANCELLED
    loaded = await service.get_state(state.task_id, "user-a")
    assert loaded is not None
    assert loaded.execution_events[-1].type is AgentEventType.AGENT_CANCELLED

    with pytest.raises(AgentPersistenceError, match="cannot be cancelled"):
        await service.cancel(
            state.task_id,
            "user-a",
            request_id="cancel-again",
        )

    changed_payload = cancelled.model_dump(mode="python")
    changed_payload["updated_at"] = cancelled.updated_at + timedelta(seconds=1)
    changed_payload["execution_events"] = cancelled.execution_events
    changed = AgentState.model_validate(changed_payload)
    # 即使调用方构造出另一份终态，也不能重写已落库的事件/结果历史。
    changed_payload = changed.model_dump(mode="python")
    changed_payload["original_input"] = "试图篡改任务目标"
    changed = AgentState.model_validate(changed_payload)
    with pytest.raises(StaleAgentStateError, match="terminal"):
        await service.persist(changed)


async def test_stale_snapshot_cannot_overwrite_newer_state(
    db_session: AsyncSession,
) -> None:
    service = AgentStatePersistenceService(db_session)
    state = running_state()
    await service.persist(state)
    newer = AgentStateMachine.record_thinking(state, request_id="request-1")
    await service.persist(newer)

    with pytest.raises(StaleAgentStateError, match="newer"):
        await service.persist(state)


async def test_snapshot_is_redacted_and_size_limits_fail_closed(
    db_session: AsyncSession,
) -> None:
    service = AgentStatePersistenceService(db_session)
    state = running_state()
    state = AgentStateMachine.record_model_step(
        state,
        request_id="request-1",
        messages=(
            AgentMessage(
                kind=AgentMessageKind.PROVIDER_OUTPUT,
                payload={
                    "type": "provider_output",
                    "token": "secret-token",
                    "nested": {"password": "secret-password"},
                },
            ),
        ),
    )
    task = await service.persist(state)
    serialized = json.dumps(task.state_payload, ensure_ascii=False)
    assert "secret-token" not in serialized
    assert "secret-password" not in serialized
    assert serialized.count("***") >= 2

    sensitive_event = AgentEvent(
        task_id=state.task_id,
        request_id="request-1",
        type=AgentEventType.AGENT_THINKING,
        sequence=len(state.execution_events) + 1,
        step_number=state.current_step,
        summary="包含待脱敏字段的事件",
        data={"token": "event-secret", "visible": "safe"},
    )
    payload = state.model_dump(mode="python")
    payload["execution_events"] = (*state.execution_events, sensitive_event)
    state_with_event = AgentState.model_validate(payload)
    await service.persist(state_with_event)
    events = await service.list_events(state.task_id, "user-a")
    assert events[-1].event_data == {"token": "***", "visible": "safe"}

    huge_event = AgentEvent(
        task_id=state.task_id,
        request_id="request-1",
        type=AgentEventType.AGENT_THINKING,
        sequence=len(state_with_event.execution_events) + 1,
        step_number=state.current_step,
        summary="超大事件",
        data={"payload": "x" * (17 * 1024)},
    )
    payload = state_with_event.model_dump(mode="python")
    payload["execution_events"] = (*state_with_event.execution_events, huge_event)
    oversized = AgentState.model_validate(payload)
    with pytest.raises(AgentStateTooLargeError, match="event data"):
        await service.persist(oversized)
    # 事件插入和任务更新同属一个事务，失败后不能留下半条事件。
    loaded = await service.get_state(state.task_id, "user-a")
    assert loaded is not None
    assert len(loaded.execution_events) == len(state_with_event.execution_events)

    huge_messages = tuple(
        AgentMessage(
            kind=AgentMessageKind.PROVIDER_OUTPUT,
            role="assistant",
            content="x" * 100_000,
        )
        for _ in range(11)
    )
    payload = running_state().model_dump(mode="python")
    payload["messages"] = (*payload["messages"], *huge_messages)
    huge_state = AgentState.model_validate(payload)
    with pytest.raises(AgentStateTooLargeError, match="agent state"):
        await service.persist(huge_state)


async def test_resume_is_denied_without_idempotency_proof(
    db_session: AsyncSession,
) -> None:
    service = AgentStatePersistenceService(db_session)
    state = running_state()
    await service.persist(state)

    with pytest.raises(UnsafeAgentResumeError, match="idempotency"):
        await service.load_for_resume(state.task_id, "user-a")
    assert await service.load_for_resume(uuid4(), "user-a") is None
