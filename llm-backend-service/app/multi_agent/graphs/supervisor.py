"""Supervisor、并行 Worker、聚合、审查和 HITL 的 LangGraph。"""

from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, Send, interrupt

from app.multi_agent.core import MultiAgentState
from app.multi_agent.orchestrator import MultiAgentOrchestrator
from app.workflow.core.context import WorkflowRuntimeContext


async def _plan(
    state: MultiAgentState, runtime: Runtime[WorkflowRuntimeContext]
) -> MultiAgentState:
    orchestrator = runtime.context.require_service(
        "multi_agent_orchestrator", MultiAgentOrchestrator
    )
    collaboration_id = UUID(state["input_payload"]["collaboration_id"])
    task_ids = await orchestrator.ensure_plan(
        collaboration_id, request_id=runtime.context.request_id
    )
    return {
        "collaboration_id": str(collaboration_id),
        "goal": state["input_payload"].get("goal", ""),
        "task_ids": task_ids,
        "completed_tasks": [],
    }


def _dispatch(state: MultiAgentState) -> list[Send]:
    """使用 LangGraph Send 为互不依赖的证据任务建立并行分支。"""

    return [
        Send(
            "worker",
            {
                "collaboration_id": state["collaboration_id"],
                "task_id": task_id,
            },
        )
        for task_id in state.get("task_ids", [])
    ]


async def _worker(
    state: dict, runtime: Runtime[WorkflowRuntimeContext]
) -> MultiAgentState:
    orchestrator = runtime.context.require_service(
        "multi_agent_orchestrator", MultiAgentOrchestrator
    )
    result = await orchestrator.execute_task(
        UUID(state["task_id"]), request_id=runtime.context.request_id
    )
    while result.get("retryable"):
        result = await orchestrator.execute_task(
            UUID(state["task_id"]), request_id=runtime.context.request_id
        )
    result.pop("retryable", None)
    return {"completed_tasks": [result]}


async def _aggregate(
    state: MultiAgentState, runtime: Runtime[WorkflowRuntimeContext]
) -> MultiAgentState:
    orchestrator = runtime.context.require_service(
        "multi_agent_orchestrator", MultiAgentOrchestrator
    )
    result = await orchestrator.aggregate(UUID(state["collaboration_id"]))
    return {"aggregate_result": result}


async def _review(
    state: MultiAgentState, runtime: Runtime[WorkflowRuntimeContext]
) -> Command:
    orchestrator = runtime.context.require_service(
        "multi_agent_orchestrator", MultiAgentOrchestrator
    )
    review = await orchestrator.review(
        UUID(state["collaboration_id"]), state["aggregate_result"]
    )
    return Command(
        update={"review": review},
        goto="approval" if review["decision"] == "human_required" else "finish",
    )


async def _approval(
    state: MultiAgentState, runtime: Runtime[WorkflowRuntimeContext]
) -> MultiAgentState:
    decision = interrupt(
        {
            "action": "resolve_multi_agent_conflict",
            "collaboration_id": state["collaboration_id"],
            "review": state["review"],
            "aggregate_summary": {
                "successful_count": state["aggregate_result"].get("successful_count"),
                "failed_count": state["aggregate_result"].get("failed_count"),
                "unresolved_conflict_count": state["aggregate_result"].get(
                    "unresolved_conflict_count"
                ),
            },
        }
    )
    orchestrator = runtime.context.require_service(
        "multi_agent_orchestrator", MultiAgentOrchestrator
    )
    final = await orchestrator.finalize_after_approval(
        UUID(state["collaboration_id"]), state["aggregate_result"], decision
    )
    return {"result": final}


async def _finish(state: MultiAgentState) -> MultiAgentState:
    return {
        "result": {
            **state["aggregate_result"],
            "review": state["review"],
            "status": (
                "completed"
                if state["review"]["decision"] == "pass"
                else (
                    "cancelled"
                    if state["review"]["decision"] == "cancelled"
                    else "failed"
                )
            ),
        }
    }


def build_multi_agent_supervisor_graph() -> StateGraph:
    graph = StateGraph(MultiAgentState, context_schema=WorkflowRuntimeContext)
    graph.add_node("plan", _plan)
    graph.add_node("worker", _worker)
    graph.add_node("aggregate", _aggregate)
    graph.add_node("review", _review, destinations=("approval", "finish"))
    graph.add_node("approval", _approval)
    graph.add_node("finish", _finish)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", _dispatch, ["worker"])
    graph.add_edge("worker", "aggregate")
    graph.add_edge("aggregate", "review")
    graph.add_edge("approval", END)
    graph.add_edge("finish", END)
    return graph
