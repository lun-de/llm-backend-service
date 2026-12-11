"""组装并缓存进程级 Agent Runtime。"""

from functools import lru_cache

from app.agent.runtime import (
    AgentExecutor,
    AgentRuntime,
    ExecutionController,
    PlanningAgentExecutor,
)
from app.agent.planning import Planner
from app.core.config import get_settings
from app.llm.factory import get_model_router
from app.tools.executor import ToolExecutor
from app.tools.factory import get_tool_registry
from app.tools.types import ToolExecutionPolicy


@lru_cache
def get_planner() -> Planner:
    """返回复用现有 ModelRouter 的进程级结构化 Planner。"""

    return Planner(get_model_router())


@lru_cache
def get_agent_runtime() -> AgentRuntime:
    """复用进程级 Provider、Registry 和取消控制器。

    Runtime 必须保持进程级共享，否则未来取消 API 每次创建新 Controller 时将找不到
    已经运行的任务。数据库持久化和跨进程协调属于 Phase 10.10/10.11。
    """

    settings = get_settings()
    registry = get_tool_registry()
    tool_executor = ToolExecutor(
        registry,
        policy=ToolExecutionPolicy(
            timeout_seconds=settings.tool_timeout_seconds,
            max_concurrency=settings.tool_max_concurrency,
            max_batch_calls=settings.tool_max_calls,
            max_result_bytes=settings.tool_max_result_bytes,
        ),
    )
    router = get_model_router()
    executor = AgentExecutor(
        router=router,
        registry=registry,
        tool_executor=tool_executor,
    )
    planning_executor = PlanningAgentExecutor(
        router=router,
        registry=registry,
        tool_executor=tool_executor,
        planner=Planner(router),
    )
    return AgentRuntime(
        executor=executor,
        planning_executor=planning_executor,
        controller=ExecutionController(),
    )
