"""Phase 13 Supervisor 规划、执行、Usage、聚合与审查集成测试。"""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.agent import AgentStatus, AgentUsage
from app.multi_agent.core import AgentWorkResult, CollaborationPolicy
from app.multi_agent.execution import AgentExecutionOutcome
from app.multi_agent.orchestrator import MultiAgentOrchestrator
from app.multi_agent.registry import build_agent_registry
from app.repositories.multi_agent_repository import MultiAgentRepository
from app.tools.factory import get_tool_registry


class _RuntimeAdapter:
    async def execute(self, *, definition, context, request_id):
        result = SimpleNamespace(
            status=AgentStatus.COMPLETED,
            final_answer=f"{definition.agent_id} completed",
            task_id=uuid4(),
            tool_call_count=0,
            usage=AgentUsage(input_tokens=10, output_tokens=5, total_tokens=15),
        )
        return AgentExecutionOutcome(
            result=AgentWorkResult(
                summary=result.final_answer,
                structured_data={},
            ),
            agent_task_id=result.task_id,
            usage=result.usage,
            tool_call_count=0,
            llm_calls=1,
        )


@pytest.mark.asyncio
async def test_orchestrator_runs_structured_tasks_and_aggregates_usage(db_session) -> None:
    repository = MultiAgentRepository(db_session)
    collaboration = await repository.create_collaboration(
        user_id="owner",
        status="queued",
        goal="核对输入数据",
        input_payload={"records": [{"record_id": "1", "amount": 10}]},
        policy_snapshot=CollaborationPolicy().model_dump(mode="json"),
        agent_snapshots=[],
        request_hash="a" * 64,
    )
    await db_session.commit()
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    orchestrator = MultiAgentOrchestrator(
        session_factory=factory,
        registry=build_agent_registry(get_tool_registry()),
        runtime_adapter=_RuntimeAdapter(),  # type: ignore[arg-type]
    )

    task_ids = await orchestrator.ensure_plan(collaboration.id)
    assert len(task_ids) == 2
    for task_id in task_ids:
        result = await orchestrator.execute_task(UUID(task_id), request_id="request")
        assert result["status"] == "completed"
    aggregate = await orchestrator.aggregate(collaboration.id)
    review = await orchestrator.review(collaboration.id, aggregate)

    async with factory() as session:
        stored = await MultiAgentRepository(session).get_collaboration(collaboration.id)
        tasks = await MultiAgentRepository(session).list_tasks(collaboration.id)
    assert stored is not None
    assert stored.execution_count == 2
    assert stored.total_tokens == 30
    assert stored.status == "completed"
    assert all(item.output_payload for item in tasks)
    assert review["decision"] == "pass"
