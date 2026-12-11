"""Phase 13 DAG、状态隔离、Guard、聚合和 LangGraph 测试。"""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.models.multi_agent import MultiAgentCollaboration
from app.multi_agent.aggregation import ResultAggregator, ResultReviewer
from app.multi_agent.core import (
    CollaborationPolicy,
    DelegationPlan,
    DelegationTaskSpec,
)
from app.multi_agent.core.state import merge_task_result_refs
from app.multi_agent.execution import CollaborationGuardRejected, ExecutionGuard
from app.multi_agent.graphs import build_multi_agent_supervisor_graph
from app.multi_agent.orchestrator import MultiAgentOrchestrator
from app.workflow import WorkflowRuntimeContext
from app.workflow.checkpoint import InMemoryWorkflowCheckpointer


def test_delegation_plan_rejects_unknown_dependency_and_cycle() -> None:
    with pytest.raises(ValueError, match="unknown"):
        DelegationPlan(
            tasks=[
                DelegationTaskSpec(
                    task_key="a",
                    title="A",
                    objective="A",
                    capability="analysis",
                    dependencies=["missing"],
                )
            ]
        )
    with pytest.raises(ValueError, match="cycle"):
        DelegationPlan(
            tasks=[
                DelegationTaskSpec(task_key="a", title="A", objective="A", capability="analysis", dependencies=["b"]),
                DelegationTaskSpec(task_key="b", title="B", objective="B", capability="review", dependencies=["a"]),
            ]
        )


def test_parallel_state_reducer_is_idempotent_and_rejects_overwrite() -> None:
    first = [{"task_id": "a", "status": "completed", "output_ref": "a"}]
    assert merge_task_result_refs(first, first) == first
    with pytest.raises(ValueError, match="conflicting"):
        merge_task_result_refs(
            first, [{"task_id": "a", "status": "failed", "output_ref": None}]
        )


def test_execution_guard_enforces_budget_and_loop_detection() -> None:
    collaboration = MultiAgentCollaboration(
        user_id="user",
        goal="goal",
        input_payload={},
        policy_snapshot={},
        agent_snapshots=[],
        request_hash="a" * 64,
        execution_count=0,
        llm_call_count=0,
        total_tokens=0,
        estimated_cost=Decimal("0"),
        current_round=0,
    )
    policy = CollaborationPolicy(max_tasks=2, max_depth=1)
    guard = ExecutionGuard()
    with pytest.raises(CollaborationGuardRejected, match="max_tasks"):
        guard.check(collaboration, policy, task_count=3, depth=0)
    fingerprint = guard.fingerprint(goal="g", capability="analysis", payload={})
    guard.check(collaboration, policy, task_count=1, depth=0, fingerprint=fingerprint)
    guard.check(collaboration, policy, task_count=1, depth=0, fingerprint=fingerprint)
    with pytest.raises(CollaborationGuardRejected, match="loop"):
        guard.check(collaboration, policy, task_count=1, depth=0, fingerprint=fingerprint)


def test_aggregator_detects_conflict_without_last_write_wins() -> None:
    aggregation = ResultAggregator().aggregate(
        [
            {"task_id": "a", "status": "completed", "output": {"structured_data": {"amount": 10}}},
            {"task_id": "b", "status": "completed", "output": {"structured_data": {"amount": 11}}},
        ]
    )
    assert aggregation.result["unresolved_conflict_count"] == 1
    assert aggregation.conflicts[0].field_path == "amount"
    assert ResultReviewer().review(aggregation).decision == "human_required"


class _FakeOrchestrator(MultiAgentOrchestrator):
    def __init__(self) -> None:
        self.executed: list[str] = []

    async def ensure_plan(self, collaboration_id, *, request_id="request"):
        return [str(uuid4()), str(uuid4())]

    async def execute_task(self, task_id, *, request_id):
        self.executed.append(str(task_id))
        return {"task_id": str(task_id), "status": "completed", "output_ref": str(task_id)}

    async def aggregate(self, collaboration_id):
        return {"status": "completed", "successful_count": 2, "failed_count": 0, "unresolved_conflict_count": 0}

    async def review(self, collaboration_id, aggregate_result):
        return {"decision": "pass", "confidence": 1.0, "reasons": [], "missing_fields": []}


@pytest.mark.asyncio
async def test_supervisor_graph_fan_out_fan_in_and_review() -> None:
    graph = build_multi_agent_supervisor_graph().compile(
        checkpointer=InMemoryWorkflowCheckpointer().saver
    )
    orchestrator = _FakeOrchestrator()
    workflow_id = uuid4()
    result = await graph.ainvoke(
        {"input_payload": {"collaboration_id": str(uuid4()), "goal": "test"}},
        config={"configurable": {"thread_id": "multi-agent-test"}},
        context=WorkflowRuntimeContext(
            user_id="user",
            workflow_id=workflow_id,
            execution_id=uuid4(),
            request_id="request",
            services={"multi_agent_orchestrator": orchestrator},
        ),
    )
    assert len(orchestrator.executed) == 2
    assert result["result"]["review"]["decision"] == "pass"
