"""Phase 12.11 Workflow API、事件补偿和用户隔离测试。"""

from httpx import ASGITransport, AsyncClient

from app.api.v1.workflows import get_workflow_service
from app.core.config import Settings
from app.main import create_app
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
        return WorkflowService(
            session=db_session,
            registry=app.state.workflow_runtime.registry,
            dispatcher=PostgresDispatcher(),
        )

    app.dependency_overrides[get_workflow_service] = override
    return app


async def test_workflow_create_query_events_idempotency_and_isolation(db_session) -> None:
    app = _app(db_session)
    transport = ASGITransport(app=app)
    payload = {
        "workflow_type": "reconciliation",
        "input": {"sources": ["mock"]},
        "idempotency_key": "workflow-api-1",
    }
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/api/v1/workflows",
            headers={"X-User-ID": "owner", "X-Request-ID": "workflow-request"},
            json=payload,
        )
        repeated = await client.post(
            "/api/v1/workflows", headers={"X-User-ID": "owner"}, json=payload
        )
        workflow_id = created.json()["data"]["task"]["id"]
        task = await client.get(
            f"/api/v1/workflows/{workflow_id}", headers={"X-User-ID": "owner"}
        )
        events = await client.get(
            f"/api/v1/workflows/{workflow_id}/events?after_sequence=0",
            headers={"X-User-ID": "owner"},
        )
        hidden = await client.get(
            f"/api/v1/workflows/{workflow_id}", headers={"X-User-ID": "other"}
        )

    assert created.status_code == 200
    assert created.json()["data"]["created"] is True
    assert repeated.json()["data"]["created"] is False
    assert task.json()["data"]["status"] == "queued"
    assert [item["sequence"] for item in events.json()["data"]] == [1]
    assert hidden.status_code == 404


async def test_openapi_contains_workflow_contract(db_session) -> None:
    app = _app(db_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/openapi.json")
    paths = response.json()["paths"]
    assert "/api/v1/workflows" in paths
    assert "/api/v1/workflows/{workflow_id}/events/stream" in paths
    assert "/api/v1/workflow-approvals/{approval_id}/decision" in paths
