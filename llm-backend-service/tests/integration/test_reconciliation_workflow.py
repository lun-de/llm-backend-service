"""Phase 12.10 综合对账 Graph 测试。"""

from types import MappingProxyType
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.workflow.core.context import WorkflowRuntimeContext
from app.workflow.reconciliation import build_reconciliation_graph
from app.workflow.reconciliation.sources import MockReconciliationSource


def _context(sources) -> WorkflowRuntimeContext:
    return WorkflowRuntimeContext(
        user_id="user-a",
        workflow_id=uuid4(),
        execution_id=uuid4(),
        request_id="request-reconciliation",
        services={"reconciliation_sources": sources},
    )


@pytest.mark.asyncio
async def test_reconciliation_parallel_sources_low_risk_auto_completes() -> None:
    graph = build_reconciliation_graph().compile(checkpointer=InMemorySaver())
    sources = {
        "left": MockReconciliationSource([{"record_id": "1", "amount": 10}]),
        "right": MockReconciliationSource([{"record_id": "1", "amount": 10}]),
    }
    result = await graph.ainvoke(
        {
            "input_payload": {
                "sources": ["left", "right"],
                "approval_threshold": 0.7,
            }
        },
        config={"configurable": {"thread_id": str(uuid4())}},
        context=_context(sources),
    )
    assert result["result"]["difference_count"] == 0
    assert result["result"]["analysis"]["status"] == "skipped"
    assert {row["data_source"] for row in result["collected"]} == {"mock"}


@pytest.mark.asyncio
async def test_reconciliation_high_risk_interrupts_and_resumes() -> None:
    graph = build_reconciliation_graph().compile(checkpointer=InMemorySaver())
    sources = {
        "left": MockReconciliationSource(
            [
                {"record_id": "1", "amount": 10},
                {"record_id": "2", "amount": 20},
            ]
        ),
        "right": MockReconciliationSource(
            [
                {"record_id": "1", "amount": 11},
                {"record_id": "2", "amount": 21},
            ]
        ),
    }
    context = _context(sources)
    config = {"configurable": {"thread_id": str(uuid4())}}
    interrupted = await graph.ainvoke(
        {"input_payload": {"sources": ["left", "right"], "approval_threshold": 0.5}},
        config=config,
        context=context,
    )
    assert "__interrupt__" in interrupted
    resumed = await graph.ainvoke(
        Command(resume={"decision": "approve"}),
        config=config,
        context=context,
    )
    assert resumed["result"]["difference_count"] == 2
    assert resumed["result"]["approval"] == {"decision": "approve"}
