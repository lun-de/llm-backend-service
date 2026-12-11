"""演示 Send Fan-out/Fan-in、Reducer、Command 和条件路由。"""

import operator
from typing import Annotated, Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send
from typing_extensions import TypedDict


class ParallelState(TypedDict, total=False):
    items: list[int]
    item: int
    branch_values: Annotated[list[int], operator.add]
    total: int
    route: str
    result: dict[str, Any]


def _fan_out(state: ParallelState) -> list[Send]:
    return [Send("square", {"item": item}) for item in state.get("items", [])]


async def _square(state: ParallelState) -> ParallelState:
    return {"branch_values": [state["item"] ** 2]}


async def _aggregate(state: ParallelState) -> Command:
    total = sum(state.get("branch_values", []))
    route = "large" if total >= 10 else "small"
    return Command(update={"total": total, "route": route}, goto=route)


async def _finish(state: ParallelState) -> ParallelState:
    return {"result": {"total": state["total"], "route": state["route"]}}


def build_parallel_graph() -> StateGraph:
    graph = StateGraph(ParallelState)
    graph.add_node("square", _square)
    graph.add_node("aggregate", _aggregate, destinations=("small", "large"))
    graph.add_node("small", _finish)
    graph.add_node("large", _finish)
    graph.add_conditional_edges(START, _fan_out, ["square"])
    graph.add_edge("square", "aggregate")
    graph.add_edge("small", END)
    graph.add_edge("large", END)
    return graph
