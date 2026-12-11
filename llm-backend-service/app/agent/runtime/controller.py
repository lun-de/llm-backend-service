"""Agent 总超时、主动取消和活动任务生命周期控制。"""

import asyncio
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable
from uuid import UUID

from app.agent.core import (
    AgentError,
    AgentExecutionContext,
    AgentResult,
    AgentState,
    AgentStateMachine,
    AgentStatus,
)

if TYPE_CHECKING:
    from app.agent.core import AgentContext
    from app.agent.runtime.base import BaseAgent
    from app.agent.runtime.executor import AgentExecutor
    from app.agent.runtime.planning_executor import PlanningAgentExecutor


class CancellationToken:
    """ExecutionController 持有的进程内主动取消标记。"""

    def __init__(self) -> None:
        self._event = asyncio.Event()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        self._event.set()


@dataclass(slots=True)
class _ExecutionHandle:
    token: CancellationToken
    task: asyncio.Task[AgentState]
    latest_state: AgentState
    request_id: str


class ExecutionController:
    """确保每个任务有独立 timeout、取消令牌和最新状态快照。

    活动 Handle 只存在于当前进程。跨进程取消和恢复不在 Phase 10.3 的能力范围内。
    """

    def __init__(self) -> None:
        self._active: dict[UUID, _ExecutionHandle] = {}

    @property
    def active_task_ids(self) -> frozenset[UUID]:
        return frozenset(self._active)

    def cancel(self, task_id: UUID) -> bool:
        """请求取消活动任务；不存在或已结束时返回 False。"""

        handle = self._active.get(task_id)
        if handle is None:
            return False
        handle.token.cancel()
        handle.task.cancel()
        return True

    async def execute(
        self,
        *,
        executor: "AgentExecutor | PlanningAgentExecutor",
        agent: "BaseAgent",
        context: "AgentContext",
        execution: AgentExecutionContext,
        initial_state: AgentState,
        state_sink: Callable[[AgentState], Awaitable[object]] | None = None,
    ) -> AgentResult:
        if execution.task_id in self._active:
            raise RuntimeError(f"Agent task is already running: {execution.task_id}")

        # Sink 失败时不能继续执行一个无法建立持久化任务记录的 Agent。
        if state_sink is not None:
            await state_sink(initial_state)

        # Executor 的观察器是同步回调，而数据库写入是异步操作。这里用单消费者队列
        # 串行保存中间快照：既不阻塞模型/工具回调，也不会让同一个 AsyncSession 并发使用。
        state_queue: asyncio.Queue[AgentState | None] | None = None
        sink_worker: asyncio.Task[None] | None = None
        if state_sink is not None:
            state_queue = asyncio.Queue()
            sink_errors: list[BaseException] = []

            async def consume_states() -> None:
                assert state_queue is not None
                while True:
                    snapshot = await state_queue.get()
                    try:
                        if snapshot is None:
                            if sink_errors:
                                raise sink_errors[0]
                            return
                        try:
                            await state_sink(snapshot)
                        except BaseException as exc:
                            # 继续排空队列，避免 queue.join 永久等待；flush 时把首个
                            # 持久化错误交还调用方，绝不把失败伪装成成功。
                            sink_errors.append(exc)
                    finally:
                        state_queue.task_done()

            sink_worker = asyncio.create_task(consume_states())

        token = CancellationToken()
        handle_ref: _ExecutionHandle | None = None

        def observe(state: AgentState) -> None:
            if handle_ref is not None:
                handle_ref.latest_state = state
            if state_queue is not None:
                state_queue.put_nowait(state)

        worker = asyncio.create_task(
            executor.execute(
                agent=agent,
                context=context,
                execution=execution,
                initial_state=initial_state,
                cancellation=token,
                state_observer=observe,
            )
        )
        handle_ref = _ExecutionHandle(
            token=token,
            task=worker,
            latest_state=initial_state,
            request_id=execution.request_id,
        )
        self._active[execution.task_id] = handle_ref

        try:
            async with asyncio.timeout(execution.config.timeout_seconds):
                state = await worker
            await self._flush_state_sink(state_queue, sink_worker)
            return AgentResult.from_state(state)
        except TimeoutError:
            state = handle_ref.latest_state
            if state.execution_status in {AgentStatus.PENDING, AgentStatus.RUNNING}:
                state = AgentStateMachine.fail(
                    state,
                    request_id=execution.request_id,
                    error=AgentError(
                        code="AGENT_TIMEOUT",
                        message="Agent execution exceeded the configured timeout",
                        retryable=False,
                    ),
                )
            if state_queue is not None:
                state_queue.put_nowait(state)
            await self._flush_state_sink(state_queue, sink_worker)
            return AgentResult.from_state(state)
        except asyncio.CancelledError:
            if not token.is_cancelled:
                # 调用当前 Runtime 的上层协程被取消时不能伪装成用户主动取消。
                raise
            state = handle_ref.latest_state
            if state.execution_status in {AgentStatus.PENDING, AgentStatus.RUNNING}:
                state = AgentStateMachine.cancel(
                    state,
                    request_id=execution.request_id,
                )
            if state_queue is not None:
                state_queue.put_nowait(state)
            await self._flush_state_sink(state_queue, sink_worker)
            return AgentResult.from_state(state)
        finally:
            if not worker.done():
                worker.cancel()
            if sink_worker is not None and not sink_worker.done():
                sink_worker.cancel()
            self._active.pop(execution.task_id, None)

    @staticmethod
    async def _flush_state_sink(
        queue: asyncio.Queue[AgentState | None] | None,
        worker: asyncio.Task[None] | None,
    ) -> None:
        """等待已观察快照按序落库，并正常结束持久化消费者。"""

        if queue is None or worker is None:
            return
        await queue.join()
        queue.put_nowait(None)
        await worker
