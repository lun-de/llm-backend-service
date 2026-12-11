"""创建 Agent 任务并委托 Controller 执行的应用层入口。"""

from datetime import UTC, datetime, timedelta
from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

from app.agent.core import (
    AgentConfig,
    AgentContext,
    AgentExecutionContext,
    AgentResult,
    AgentState,
    AgentStateMachine,
)
from app.agent.runtime.base import BaseAgent
from app.agent.runtime.controller import ExecutionController
from app.agent.runtime.executor import AgentExecutor
from app.agent.runtime.planning_executor import PlanningAgentExecutor
from app.security.context import SecurityContext


class AgentRuntime:
    """对上层隐藏 State 创建、deadline 和 Controller 细节。"""

    def __init__(
        self,
        *,
        executor: AgentExecutor,
        planning_executor: PlanningAgentExecutor | None = None,
        controller: ExecutionController | None = None,
        agent: BaseAgent | None = None,
    ) -> None:
        self.executor = executor
        self.planning_executor = planning_executor
        self.controller = controller or ExecutionController()
        self.agent = agent or BaseAgent()

    async def run(
        self,
        *,
        context: AgentContext,
        config: AgentConfig | None = None,
        request_id: str | None = None,
        task_id: UUID | None = None,
        state_sink: Callable[[AgentState], Awaitable[object]] | None = None,
        security_context: SecurityContext | None = None,
    ) -> AgentResult:
        task_config = config or AgentConfig()
        resolved_task_id = task_id or uuid4()
        resolved_request_id = request_id or str(uuid4())
        now = datetime.now(UTC)
        state = AgentStateMachine.create(
            context,
            task_id=resolved_task_id,
            now=now,
        )
        state = AgentStateMachine.start(
            state,
            request_id=resolved_request_id,
            now=now,
        )
        execution = AgentExecutionContext(
            task_id=resolved_task_id,
            user_id=context.user_id,
            request_id=resolved_request_id,
            config=task_config,
            started_at=now,
            deadline_at=now + timedelta(seconds=task_config.timeout_seconds),
            security_context=security_context,
        )
        if task_config.enable_planning and self.planning_executor is None:
            raise RuntimeError("Planning is enabled but no planning executor is configured")
        selected_executor = (
            self.planning_executor if task_config.enable_planning else self.executor
        )
        # 上面的配置校验已保证 Planning 分支非空。
        assert selected_executor is not None
        return await self.controller.execute(
            executor=selected_executor,
            agent=self.agent,
            context=context,
            execution=execution,
            initial_state=state,
            state_sink=state_sink,
        )

    def cancel(self, task_id: UUID) -> bool:
        """取消当前进程中正在执行的任务。"""

        return self.controller.cancel(task_id)
