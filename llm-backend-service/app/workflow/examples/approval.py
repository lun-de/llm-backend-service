"""用于验证 interrupt/Command(resume) 语义的人工审批 Graph。"""

from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from typing_extensions import TypedDict


class ApprovalState(TypedDict, total=False):
    amount: float
    prepared_count: int
    decision: dict[str, Any]
    result: dict[str, Any]


async def _prepare(state: ApprovalState) -> ApprovalState:
    # interrupt 所在节点恢复时会从头执行，因此这里只能做可重入的纯状态计算。
    return {"prepared_count": 1}


async def _approve(state: ApprovalState) -> ApprovalState:
    decision = interrupt(
        {"action": "release_payment", "amount": state["amount"]}
    )
    approved = decision.get("decision") == "approve"
    return {
        "decision": decision,
        "result": {"approved": approved, "amount": state["amount"]},
    }


def build_approval_graph() -> StateGraph:
    graph = StateGraph(ApprovalState)
    graph.add_node("prepare", _prepare)
    graph.add_node("approval", _approve)
    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "approval")
    graph.add_edge("approval", END)
    return graph
