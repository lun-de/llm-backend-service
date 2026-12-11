"""Phase 10.2 Agent Core 的领域模型与状态机测试。"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.agent.core import (
    AgentConfig,
    AgentContext,
    AgentError,
    AgentEvent,
    AgentEventType,
    AgentExecutionContext,
    AgentMessage,
    AgentMessageKind,
    AgentResult,
    AgentState,
    AgentStateMachine,
    AgentStatus,
    AgentToolResult,
    AgentUsage,
    InvalidAgentStateTransition,
)


NOW = datetime(2026, 11, 23, 8, 0, tzinfo=UTC)


def context(*, with_history: bool = False) -> AgentContext:
    history = (
        AgentMessage(kind=AgentMessageKind.INPUT, role="user", content="旧问题"),
        AgentMessage(kind=AgentMessageKind.PROVIDER_OUTPUT, role="assistant", content="旧回答"),
    ) if with_history else ()
    return AgentContext(
        user_id="user-a",
        conversation_id=uuid4(),
        original_input="分析昨天的订单对账情况",
        conversation_history=history,
        allowed_tool_names=("query_order_count", "query_reconciliation_status"),
    )


def running_state() -> AgentState:
    state = AgentStateMachine.create(context(), task_id=uuid4(), now=NOW)
    return AgentStateMachine.start(
        state,
        request_id="request-1",
        now=NOW + timedelta(seconds=1),
    )


def test_agent_config_is_strict_frozen_and_serializable() -> None:
    config = AgentConfig(
        max_steps=8,
        max_tool_calls=12,
        timeout_seconds=90,
        max_retries=1,
        enable_planning=True,
        enable_streaming=True,
        model=" qwen3:8b ",
        temperature=0.2,
    )

    assert config.model == "qwen3:8b"
    assert AgentConfig.model_validate_json(config.model_dump_json()) == config
    with pytest.raises(ValidationError):
        AgentConfig(max_steps=0)
    with pytest.raises(ValidationError):
        AgentConfig.model_validate({"unknown": True})
    with pytest.raises(ValidationError):
        config.max_steps = 99  # type: ignore[misc]


def test_context_separates_conversation_history_from_execution_state() -> None:
    agent_context = context(with_history=True)
    state = AgentStateMachine.create(agent_context, task_id=uuid4(), now=NOW)

    assert len(agent_context.conversation_history) == 2
    assert len(state.messages) == 1
    assert state.messages[0].content == agent_context.original_input
    assert state.execution_events == ()
    assert state.execution_status == AgentStatus.PENDING


def test_execution_context_has_serializable_deadline_and_rejects_invalid_time() -> None:
    execution = AgentExecutionContext(
        task_id=uuid4(),
        user_id="user-a",
        request_id="request-1",
        config=AgentConfig(timeout_seconds=60),
        started_at=NOW,
        deadline_at=NOW + timedelta(seconds=60),
    )

    restored = AgentExecutionContext.model_validate_json(execution.model_dump_json())
    assert restored == execution
    with pytest.raises(ValidationError):
        AgentExecutionContext(
            task_id=uuid4(),
            user_id="user-a",
            request_id="request-1",
            started_at=NOW,
            deadline_at=NOW,
        )


def test_state_machine_returns_new_snapshots_and_orders_events() -> None:
    pending = AgentStateMachine.create(context(), task_id=uuid4(), now=NOW)
    running = AgentStateMachine.start(
        pending, request_id="request-1", now=NOW + timedelta(seconds=1)
    )
    thinking = AgentStateMachine.record_thinking(
        running, request_id="request-1", now=NOW + timedelta(seconds=2)
    )
    stepped = AgentStateMachine.record_model_step(
        thinking,
        request_id="request-1",
        messages=(
            AgentMessage(
                kind=AgentMessageKind.PROVIDER_OUTPUT,
                payload={"type": "function_call", "call_id": "call-1"},
            ),
        ),
        usage=AgentUsage(input_tokens=10, output_tokens=3, total_tokens=13),
        now=NOW + timedelta(seconds=3),
    )

    assert pending.execution_status == AgentStatus.PENDING
    assert running.execution_status == AgentStatus.RUNNING
    assert thinking.current_step == 0
    assert stepped.current_step == 1
    assert stepped.aggregate_usage.total_tokens == 13
    assert [event.sequence for event in stepped.execution_events] == [1, 2, 3]
    assert [event.type for event in stepped.execution_events] == [
        AgentEventType.AGENT_STARTED,
        AgentEventType.AGENT_THINKING,
        AgentEventType.AGENT_STEP_COMPLETED,
    ]


def test_tool_results_preserve_call_ids_partial_failure_and_event_summary() -> None:
    state = running_state()
    state = AgentStateMachine.record_tool_call_started(
        state,
        request_id="request-1",
        tool_call_id="call-count",
        tool_name="query_order_count",
    )
    state = AgentStateMachine.record_tool_call_started(
        state,
        request_id="request-1",
        tool_call_id="call-status",
        tool_name="query_reconciliation_status",
    )
    success = AgentToolResult(
        tool_call_id="call-count",
        tool_name="query_order_count",
        success=True,
        data={"order_count": 100},
        execution_time_ms=4.2,
        result_summary="订单数量查询完成",
    )
    failure = AgentToolResult(
        tool_call_id="call-status",
        tool_name="query_reconciliation_status",
        success=False,
        error=AgentError(code="UPSTREAM_TIMEOUT", message="上游超时", retryable=True),
        execution_time_ms=50,
        result_summary="对账状态查询失败",
    )

    updated = AgentStateMachine.record_tool_results(
        state,
        request_id="request-1",
        results=(success, failure),
        now=NOW + timedelta(seconds=2),
    )

    assert updated.tool_call_count == 2
    assert [item.tool_call_id for item in updated.tool_results] == [
        "call-count",
        "call-status",
    ]
    assert [event.type for event in updated.execution_events[-2:]] == [
        AgentEventType.TOOL_CALL_COMPLETED,
        AgentEventType.TOOL_CALL_FAILED,
    ]
    assert updated.execution_events[-1].data == {
        "success": False,
        "execution_time_ms": 50.0,
        "error_code": "UPSTREAM_TIMEOUT",
    }


def test_terminal_transitions_and_result_mapping() -> None:
    completed = AgentStateMachine.complete(
        running_state(),
        request_id="request-1",
        final_answer=" 对账正常 ",
        now=NOW + timedelta(seconds=5),
    )
    result = AgentResult.from_state(completed)

    assert completed.final_answer == "对账正常"
    assert result.status == AgentStatus.COMPLETED
    assert result.event_count == 2
    assert AgentResult.model_validate_json(result.model_dump_json()) == result

    failed = AgentStateMachine.fail(
        running_state(),
        request_id="request-1",
        error=AgentError(code="PROVIDER_TIMEOUT", message="模型超时", retryable=True),
        now=NOW + timedelta(seconds=5),
    )
    assert AgentResult.from_state(failed).error.code == "PROVIDER_TIMEOUT"  # type: ignore[union-attr]

    cancelled = AgentStateMachine.cancel(
        AgentStateMachine.create(context(), now=NOW),
        request_id="request-1",
        now=NOW + timedelta(seconds=1),
    )
    assert AgentResult.from_state(cancelled).status == AgentStatus.CANCELLED

    running_with_call = AgentStateMachine.record_tool_call_started(
        running_state(),
        request_id="request-1",
        tool_call_id="in-flight-call",
        tool_name="query_order_count",
    )
    cancelled_with_call = AgentStateMachine.cancel(
        running_with_call,
        request_id="request-1",
    )
    assert cancelled_with_call.tool_call_count == 1
    assert cancelled_with_call.tool_results == ()


def test_terminal_state_is_irreversible_and_invalid_payloads_are_rejected() -> None:
    completed = AgentStateMachine.complete(
        running_state(), request_id="request-1", final_answer="完成"
    )

    with pytest.raises(InvalidAgentStateTransition):
        AgentStateMachine.record_thinking(completed, request_id="request-1")
    with pytest.raises(InvalidAgentStateTransition):
        AgentStateMachine.cancel(completed, request_id="request-1")
    with pytest.raises(ValidationError):
        AgentState(
            task_id=uuid4(),
            user_id="user-a",
            original_input="任务",
            execution_status=AgentStatus.COMPLETED,
        )
    with pytest.raises(ValidationError):
        AgentResult.from_state(running_state())


def test_events_reject_private_reasoning_and_round_trip_state_json() -> None:
    with pytest.raises(ValidationError):
        AgentEvent(
            task_id=uuid4(),
            request_id="request-1",
            type=AgentEventType.AGENT_THINKING,
            sequence=1,
            step_number=0,
            summary="正在分析",
            data={"nested": {"chain_of_thought": "不应保存的内部推理"}},
        )

    state = AgentStateMachine.record_model_step(
        running_state(),
        request_id="request-1",
        usage=AgentUsage(input_tokens=2, output_tokens=1, total_tokens=3),
    )
    restored = AgentState.model_validate_json(state.model_dump_json())
    assert restored == state
    assert restored.execution_events[-1].task_id == restored.task_id


def test_state_rejects_inconsistent_event_and_tool_counters() -> None:
    foreign_event = AgentEvent(
        task_id=uuid4(),
        request_id="request-1",
        type=AgentEventType.AGENT_STARTED,
        sequence=1,
        step_number=0,
        summary="开始",
    )
    with pytest.raises(ValidationError):
        AgentState(
            task_id=uuid4(),
            user_id="user-a",
            original_input="任务",
            execution_events=(foreign_event,),
        )
    with pytest.raises(ValidationError):
        AgentState(
            task_id=uuid4(),
            user_id="user-a",
            original_input="任务",
            tool_call_count=1,
        )
