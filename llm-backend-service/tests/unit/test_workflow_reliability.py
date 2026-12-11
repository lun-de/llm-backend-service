"""Phase 12.8 并行编排与可靠性测试。"""

import asyncio

import pytest

from app.workflow.examples.parallel import build_parallel_graph
from app.workflow.reliability import (
    NodeExecutionPolicy,
    WorkflowErrorCategory,
    WorkflowExecutionError,
    execute_with_policy,
)


@pytest.mark.asyncio
async def test_send_fanout_reducer_fanin_and_command_route() -> None:
    graph = build_parallel_graph().compile()
    result = await graph.ainvoke({"items": [1, 2, 3]})
    assert sorted(result["branch_values"]) == [1, 4, 9]
    assert result["result"] == {"total": 14, "route": "large"}


@pytest.mark.asyncio
async def test_retry_uses_exponential_backoff_then_succeeds() -> None:
    attempts = 0
    delays: list[float] = []

    async def operation() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ConnectionError("temporary")
        return "ok"

    async def record_sleep(delay: float) -> None:
        delays.append(delay)

    result = await execute_with_policy(
        operation,
        policy=NodeExecutionPolicy(
            max_attempts=3, timeout_seconds=1, initial_backoff_seconds=0.1
        ),
        sleep=record_sleep,
    )
    assert result == "ok"
    assert delays == [0.1, 0.2]


@pytest.mark.asyncio
async def test_permanent_failure_is_not_retried_and_fallback_is_explicit() -> None:
    attempts = 0

    async def operation() -> str:
        nonlocal attempts
        attempts += 1
        raise ValueError("bad input")

    async def fallback(exc: Exception) -> str:
        return f"fallback:{type(exc).__name__}"

    result = await execute_with_policy(
        operation,
        policy=NodeExecutionPolicy(max_attempts=5),
        fallback=fallback,
    )
    assert result == "fallback:ValueError"
    assert attempts == 1


@pytest.mark.asyncio
async def test_timeout_becomes_retryable_classified_error() -> None:
    async def operation() -> None:
        await asyncio.sleep(0.05)

    with pytest.raises(WorkflowExecutionError) as caught:
        await execute_with_policy(
            operation,
            policy=NodeExecutionPolicy(max_attempts=1, timeout_seconds=0.001),
        )
    assert caught.value.category == WorkflowErrorCategory.TRANSIENT
    assert caught.value.retryable is True
