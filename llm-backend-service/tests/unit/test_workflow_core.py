"""Phase 12.5 Workflow Core、Registry、编译缓存和执行测试。"""

from typing import Literal
from uuid import uuid4

import pytest
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from typing_extensions import TypedDict

from app.workflow import (
    GraphCompiler,
    GraphRegistry,
    WorkflowDefinition,
    WorkflowEngine,
    WorkflowRuntimeContext,
)
from app.workflow.checkpoint import InMemoryWorkflowCheckpointer
from app.workflow.core.reducers import (
    WorkflowStateConflict,
    append_unique_strings,
    merge_branch_results,
)


class DemoState(TypedDict, total=False):
    value: int
    route: Literal["high", "low"]
    owner_seen: str


def _demo_graph() -> StateGraph:
    graph = StateGraph(DemoState, context_schema=WorkflowRuntimeContext)

    async def classify(
        state: DemoState, runtime: Runtime[WorkflowRuntimeContext]
    ) -> DemoState:
        return {
            "route": "high" if state["value"] >= 10 else "low",
            "owner_seen": runtime.context.user_id,
        }

    async def high(state: DemoState) -> DemoState:
        return {"value": state["value"] * 2}

    async def low(state: DemoState) -> DemoState:
        return {"value": state["value"] + 1}

    graph.add_node("classify", classify)
    graph.add_node("high", high)
    graph.add_node("low", low)
    graph.add_edge(START, "classify")
    graph.add_conditional_edges(
        "classify", lambda state: state["route"], {"high": "high", "low": "low"}
    )
    graph.add_edge("high", END)
    graph.add_edge("low", END)
    return graph


def _runtime(user_id: str = "user-1") -> WorkflowRuntimeContext:
    return WorkflowRuntimeContext(
        user_id=user_id,
        workflow_id=uuid4(),
        execution_id=uuid4(),
        request_id="request-1",
    )


def _engine() -> tuple[WorkflowEngine, GraphCompiler]:
    registry = GraphRegistry()
    registry.register(
        WorkflowDefinition(
            name="demo_workflow",
            version="1.0",
            description="测试条件路由",
            builder=_demo_graph,
        ),
        default=True,
    )
    registry.freeze()
    checkpointer = InMemoryWorkflowCheckpointer()
    compiler = GraphCompiler(registry, checkpointer=checkpointer.saver)
    return WorkflowEngine(compiler), compiler


def test_reducers_are_idempotent_and_reject_conflicts() -> None:
    assert append_unique_strings(["a", "b"], ["b", "c", " "]) == ["a", "b", "c"]
    assert merge_branch_results({"a": {"count": 1}}, {"a": {"count": 1}}) == {
        "a": {"count": 1}
    }
    with pytest.raises(WorkflowStateConflict):
        merge_branch_results({"a": 1}, {"a": 2})


def test_registry_is_versioned_and_freezes() -> None:
    registry = GraphRegistry()
    definition = WorkflowDefinition("demo_workflow", "1.0", "demo", _demo_graph)
    registry.register(definition, default=True)
    assert registry.resolve("demo_workflow") is definition
    registry.freeze()
    with pytest.raises(RuntimeError, match="frozen"):
        registry.register(
            WorkflowDefinition("another_workflow", "1.0", "another", _demo_graph)
        )


@pytest.mark.asyncio
async def test_engine_reuses_compiled_graph_and_injects_context() -> None:
    engine, compiler = _engine()
    first = await engine.invoke(
        name="demo_workflow",
        version=None,
        thread_id="thread-high",
        state={"value": 12},
        context=_runtime("owner-a"),
    )
    first_graph = compiler.get("demo_workflow", "1.0")
    second_graph = compiler.get("demo_workflow", "1.0")

    assert first["value"] == 24
    assert first["route"] == "high"
    assert first["owner_seen"] == "owner-a"
    assert first_graph is second_graph
    assert compiler.compiled_count == 1


@pytest.mark.asyncio
async def test_engine_streams_node_updates() -> None:
    engine, _ = _engine()
    updates = [
        item
        async for item in engine.stream(
            name="demo_workflow",
            version="1.0",
            thread_id="thread-stream",
            state={"value": 2},
            context=_runtime(),
        )
    ]
    assert [next(iter(item.update)) for item in updates] == ["classify", "low"]
    assert updates[-1].update["low"]["value"] == 3


@pytest.mark.asyncio
async def test_checkpoints_are_isolated_by_thread() -> None:
    engine, compiler = _engine()
    await engine.invoke(
        name="demo_workflow",
        version="1.0",
        thread_id="thread-a",
        state={"value": 2},
        context=_runtime("a"),
    )
    await engine.invoke(
        name="demo_workflow",
        version="1.0",
        thread_id="thread-b",
        state={"value": 12},
        context=_runtime("b"),
    )
    graph = compiler.get("demo_workflow", "1.0")
    a = await graph.aget_state(
        {"configurable": {"thread_id": "thread-a"}}
    )
    b = await graph.aget_state(
        {"configurable": {"thread_id": "thread-b"}}
    )
    assert a.values["value"] == 3
    assert b.values["value"] == 24
