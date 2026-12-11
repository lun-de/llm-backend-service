"""Agent + RAG + Memory + HITL 的综合对账 Graph。"""

import operator
from typing import Annotated, Any
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, Send, interrupt
from typing_extensions import TypedDict

from app.workflow.core.context import WorkflowRuntimeContext


class ReconciliationState(TypedDict, total=False):
    input_payload: dict[str, Any]
    source_name: str
    collected: Annotated[list[dict[str, Any]], operator.add]
    cleaned: list[dict[str, Any]]
    quality: dict[str, Any]
    differences: list[dict[str, Any]]
    analysis: dict[str, Any]
    rag: dict[str, Any]
    memories: dict[str, Any]
    risk_score: float
    approval: dict[str, Any]
    result: dict[str, Any]


def _dispatch_sources(state: ReconciliationState) -> list[Send]:
    names = state.get("input_payload", {}).get("sources", ["mock"])
    return [Send("collect", {"source_name": name, "input_payload": state["input_payload"]}) for name in names]


async def _collect(
    state: ReconciliationState, runtime: Runtime[WorkflowRuntimeContext]
) -> ReconciliationState:
    sources = runtime.context.require_service("reconciliation_sources", dict)
    source = sources.get(state["source_name"])
    if source is None:
        raise LookupError(f"Reconciliation source is not configured: {state['source_name']}")
    rows = await source.collect(state["input_payload"].get("parameters", {}))
    return {"collected": rows}


async def _clean(state: ReconciliationState) -> ReconciliationState:
    normalized = [dict(row, amount=round(float(row.get("amount", 0)), 2)) for row in state.get("collected", [])]
    return {"cleaned": normalized}


async def _quality(state: ReconciliationState) -> ReconciliationState:
    invalid = [row for row in state["cleaned"] if not row.get("record_id")]
    return {"quality": {"total": len(state["cleaned"]), "invalid": len(invalid)}}


async def _reconcile(state: ReconciliationState) -> ReconciliationState:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in state["cleaned"]:
        grouped.setdefault(str(row.get("record_id")), []).append(row)
    differences = []
    for record_id, rows in grouped.items():
        amounts = {row["amount"] for row in rows}
        if len(amounts) > 1 or len(rows) < 2:
            differences.append({"record_id": record_id, "rows": rows})
    return {"differences": differences}


async def _enrich(
    state: ReconciliationState, runtime: Runtime[WorkflowRuntimeContext]
) -> ReconciliationState:
    prompt = f"分析以下对账差异并给出风险判断：{state['differences']}"
    agent = runtime.context.services.get("agent_adapter")
    analysis = (
        await agent.analyze(
            user_id=runtime.context.user_id,
            request_id=runtime.context.request_id,
            prompt=prompt,
        )
        if agent is not None
        else {"status": "skipped", "reason": "agent_adapter_not_configured"}
    )
    rag: dict[str, Any] = {"status": "skipped", "reason": "rag_not_configured"}
    rag_adapter = runtime.context.services.get("rag_adapter")
    kb_id = state["input_payload"].get("knowledge_base_id")
    if rag_adapter is not None and kb_id:
        rag = await rag_adapter.search(
            user_id=runtime.context.user_id,
            knowledge_base_id=UUID(kb_id),
            query=prompt,
        )
    memory_adapter = runtime.context.services.get("memory_adapter")
    memories = (
        await memory_adapter.search_text(
            user_id=runtime.context.user_id,
            request_id=runtime.context.request_id,
            query=prompt,
        )
        if memory_adapter is not None and hasattr(memory_adapter, "search_text")
        else {"status": "skipped", "reason": "memory_adapter_not_configured"}
    )
    return {"analysis": analysis, "rag": rag, "memories": memories}


async def _risk(state: ReconciliationState) -> Command:
    threshold = float(state["input_payload"].get("approval_threshold", 0.7))
    score = min(1.0, len(state["differences"]) * 0.35)
    return Command(update={"risk_score": score}, goto="approval" if score >= threshold else "auto_handle")


async def _approval(state: ReconciliationState) -> ReconciliationState:
    decision = interrupt({"action": "resolve_reconciliation", "risk_score": state["risk_score"], "differences": state["differences"]})
    return {"approval": decision}


async def _finish(state: ReconciliationState) -> ReconciliationState:
    return {"result": {
        "status": "completed",
        "difference_count": len(state.get("differences", [])),
        "risk_score": state.get("risk_score", 0),
        "approval": state.get("approval"),
        "quality": state.get("quality", {}),
        "analysis": state.get("analysis", {}),
        "rag": state.get("rag", {}),
        "memories": state.get("memories", {}),
    }}


def build_reconciliation_graph() -> StateGraph:
    graph = StateGraph(ReconciliationState, context_schema=WorkflowRuntimeContext)
    graph.add_node("collect", _collect)
    graph.add_node("clean", _clean)
    graph.add_node("quality", _quality)
    graph.add_node("reconcile", _reconcile)
    graph.add_node("enrich", _enrich)
    graph.add_node("risk", _risk, destinations=("auto_handle", "approval"))
    graph.add_node("approval", _approval)
    graph.add_node("auto_handle", _finish)
    graph.add_node("report", _finish)
    graph.add_conditional_edges(START, _dispatch_sources, ["collect"])
    graph.add_edge("collect", "clean")
    graph.add_edge("clean", "quality")
    graph.add_edge("quality", "reconcile")
    graph.add_edge("reconcile", "enrich")
    graph.add_edge("enrich", "risk")
    graph.add_edge("approval", "report")
    graph.add_edge("auto_handle", END)
    graph.add_edge("report", END)
    return graph
