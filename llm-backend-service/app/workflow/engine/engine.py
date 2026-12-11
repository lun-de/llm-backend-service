"""传输无关的 LangGraph invoke/stream 执行入口。"""

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any

from langgraph.types import Command

from app.workflow.core.context import WorkflowRuntimeContext
from app.workflow.engine.compiler import GraphCompiler


@dataclass(frozen=True, slots=True)
class WorkflowStreamUpdate:
    """Graph 原生 update 的项目内传输无关包装。"""

    workflow_name: str
    workflow_version: str
    thread_id: str
    update: Mapping[str, Any]


class WorkflowEngine:
    """统一执行已注册 Graph，不负责业务 Task 状态和 HTTP 生命周期。"""

    def __init__(self, compiler: GraphCompiler, *, recursion_limit: int = 100) -> None:
        if recursion_limit < 1:
            raise ValueError("recursion_limit must be positive")
        self.compiler = compiler
        self.recursion_limit = recursion_limit

    @staticmethod
    def _thread_id(value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("thread_id cannot be blank")
        if len(normalized) > 128:
            raise ValueError("thread_id is too long")
        return normalized

    def _config(
        self, *, thread_id: str, name: str, version: str, tenant_id: str
    ) -> dict[str, Any]:
        # 顶层 Graph 只需要全局唯一 thread_id。checkpoint_ns 是 LangGraph 留给
        # Subgraph 的内部命名空间，不能用作任意业务版本前缀。
        return {
            "configurable": {
                "thread_id": self._thread_id(thread_id),
                "checkpoint_ns": f"tenant:{tenant_id}",
            },
            "recursion_limit": self.recursion_limit,
            "metadata": {"workflow_type": name, "workflow_version": version},
        }

    async def invoke(
        self,
        *,
        name: str,
        version: str | None,
        thread_id: str,
        state: Mapping[str, Any],
        context: WorkflowRuntimeContext,
    ) -> dict[str, Any]:
        definition = self.compiler.registry.resolve(name, version)
        graph = self.compiler.get(*definition.key)
        result = await graph.ainvoke(
            dict(state),
            config=self._config(
                thread_id=thread_id,
                name=definition.name,
                version=definition.version,
                tenant_id=context.tenant_id,
            ),
            context=context,
        )
        if not isinstance(result, dict):
            raise TypeError("workflow graph must return a mapping state")
        return result

    async def stream(
        self,
        *,
        name: str,
        version: str | None,
        thread_id: str,
        state: Mapping[str, Any],
        context: WorkflowRuntimeContext,
    ) -> AsyncIterator[WorkflowStreamUpdate]:
        definition = self.compiler.registry.resolve(name, version)
        graph = self.compiler.get(*definition.key)
        async for update in graph.astream(
            dict(state),
            config=self._config(
                thread_id=thread_id,
                name=definition.name,
                version=definition.version,
                tenant_id=context.tenant_id,
            ),
            context=context,
            stream_mode="updates",
        ):
            if isinstance(update, Mapping):
                yield WorkflowStreamUpdate(
                    workflow_name=definition.name,
                    workflow_version=definition.version,
                    thread_id=self._thread_id(thread_id),
                    update=dict(update),
                )

    async def resume(
        self,
        *,
        name: str,
        version: str | None,
        thread_id: str,
        decision: Mapping[str, Any],
        context: WorkflowRuntimeContext,
    ) -> dict[str, Any]:
        """使用官方 Command(resume=...) 从最近的 interrupt Checkpoint 恢复。"""

        definition = self.compiler.registry.resolve(name, version)
        graph = self.compiler.get(*definition.key)
        result = await graph.ainvoke(
            Command(resume=dict(decision)),
            config=self._config(
                thread_id=thread_id,
                name=definition.name,
                version=definition.version,
                tenant_id=context.tenant_id,
            ),
            context=context,
        )
        if not isinstance(result, dict):
            raise TypeError("workflow graph must return a mapping state")
        return result
