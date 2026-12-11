"""Phase 13 Multi-Agent API 创建、幂等、查询与隔离测试。"""

from httpx import ASGITransport, AsyncClient

from app.api.v1.multi_agents import get_multi_agent_service
from app.core.config import Settings
from app.main import create_app
from app.services.multi_agent_service import MultiAgentService
from app.services.workflow_service import WorkflowService
from app.workflow.worker.dispatcher import PostgresDispatcher


def _app(db_session):
    app = create_app(
        Settings(
            app_env="test",
            metrics_enabled=False,
            rate_limit_enabled=False,
            workflow_checkpoint_backend="memory",
            _env_file=None,
        )
    )

    def override():
        workflow = WorkflowService(
            session=db_session,
            registry=app.state.workflow_runtime.registry,
            dispatcher=PostgresDispatcher(),
        )
        return MultiAgentService(
            session=db_session,
            registry=app.state.multi_agent_registry,
            workflow_service=workflow,
        )

    app.dependency_overrides[get_multi_agent_service] = override
    return app


async def test_multi_agent_create_idempotency_query_and_isolation(db_session) -> None:
    app = _app(db_session)
    payload = {"goal": "核对两份账单", "input": {"records": []}, "idempotency_key": "ma-1"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post("/api/v1/multi-agent/tasks", headers={"X-User-ID": "owner"}, json=payload)
        repeated = await client.post("/api/v1/multi-agent/tasks", headers={"X-User-ID": "owner"}, json=payload)
        task_id = created.json()["data"]["task"]["id"]
        fetched = await client.get(f"/api/v1/multi-agent/tasks/{task_id}", headers={"X-User-ID": "owner"})
        hidden = await client.get(f"/api/v1/multi-agent/tasks/{task_id}", headers={"X-User-ID": "other"})
        agents = await client.get(f"/api/v1/multi-agent/tasks/{task_id}/agents", headers={"X-User-ID": "owner"})

    assert created.status_code == 200
    assert created.json()["data"]["created"] is True
    assert repeated.json()["data"]["created"] is False
    assert fetched.json()["data"]["status"] == "queued"
    assert hidden.status_code == 404
    assert len(agents.json()["data"]) == 7


async def test_openapi_contains_multi_agent_contract(db_session) -> None:
    app = _app(db_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        paths = (await client.get("/openapi.json")).json()["paths"]
    assert "/api/v1/multi-agent/tasks" in paths
    assert "/api/v1/multi-agent/tasks/{task_id}/stream" in paths
    assert "/api/v1/multi-agent/tasks/{task_id}/executions" in paths

