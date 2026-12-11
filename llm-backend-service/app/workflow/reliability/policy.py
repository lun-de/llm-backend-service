"""有界重试、指数退避、超时和显式 Fallback。"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from app.workflow.reliability.errors import classify_workflow_error

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class NodeExecutionPolicy:
    max_attempts: int = 3
    timeout_seconds: float = 30.0
    initial_backoff_seconds: float = 0.5
    backoff_factor: float = 2.0
    max_backoff_seconds: float = 30.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if self.initial_backoff_seconds < 0 or self.backoff_factor < 1:
            raise ValueError("invalid backoff configuration")


async def execute_with_policy(
    operation: Callable[[], Awaitable[T]],
    *,
    policy: NodeExecutionPolicy,
    fallback: Callable[[Exception], Awaitable[T]] | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> T:
    """只重试明确可恢复错误；耗尽后才调用显式 Fallback。"""

    last_error: Exception | None = None
    for attempt in range(1, policy.max_attempts + 1):
        try:
            async with asyncio.timeout(policy.timeout_seconds):
                return await operation()
        except Exception as exc:
            last_error = exc
            classified = classify_workflow_error(exc)
            if not classified.retryable or attempt == policy.max_attempts:
                break
            delay = min(
                policy.initial_backoff_seconds
                * (policy.backoff_factor ** (attempt - 1)),
                policy.max_backoff_seconds,
            )
            await sleep(delay)
    assert last_error is not None
    if fallback is not None:
        return await fallback(last_error)
    raise classify_workflow_error(last_error) from last_error
