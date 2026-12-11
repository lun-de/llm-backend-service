"""Phase 10.11 Agent 普通 API、SSE、隔离、分页和取消测试。"""

import asyncio
from contextlib import asynccontextmanager

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import AgentExecutor, AgentRuntime, ExecutionController
from app.api.v1.agents import get_agent_service
from app.core.config import Settings
from app.llm.types import LLMResponse, TokenUsage
from app.main import create_app
from app.schemas.agent import AgentRunRequest
from app.services.agent_service import AgentService, AgentTaskManager
from app.tools.executor import ToolExecutor
from app.tools.registry import ToolRegistry


class AgentRouterStub:
    def select_model(self, *, scenario="default", requested_model=None):
        return requested_model or "test-model"

    async def generate(self, request, **kwargs):
        return LLMResponse(
            text="Agent API 执行完成",
            model="test-model",
            provider_response_id="agent-response",
            provider_request_id=None,
            usage=TokenUsage(4, 3, 7),
        )


class BlockingAgentRouter(AgentRouterStub):
    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def generate(self, request, **kwargs):
        self.started.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


def build_runtime(router) -> AgentRuntime:
    registry = ToolRegistry()
    executor = AgentExecutor(
        router=router,
        registry=registry,
        tool_executor=ToolExecutor(registry, timeout_seconds=1),
    )
    return AgentRuntime(executor=executor, controller=ExecutionController())


def make_app(session: AsyncSession, runtime: AgentRuntime):
    settings = Settings(
        app_env="test",
        metrics_enabled=False,
        rate_limit_enabled=False,
        tool_allowed_names=[],
        _env_file=None,
    )

    @asynccontextmanager
    async def same_session():
        yield session

    manager = AgentTaskManager(runtime=runtime, session_factory=same_session)
    app = create_app(settings)
    app.state.agent_task_manager = manager

    def override_service():
        return AgentService(
            session=session,
            runtime=runtime,
            manager=manager,
            settings=settings,
        )

    app.dependency_overrides[get_agent_service] = override_service
    return app, manager, settings


async def test_agent_run_task_events_and_user_isolation(db_session: AsyncSession) -> None:
    app, _, _ = make_app(db_session, build_runtime(AgentRouterStub()))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        run = await client.post(
            "/api/v1/agents/run",
            headers={"X-User-ID": "user-a", "X-Request-ID": "agent-request"},
            json={"input": "执行分析", "allowed_tools": []},
        )
        task_id = run.json()["data"]["task_id"]
        task = await client.get(
            f"/api/v1/agents/tasks/{task_id}", headers={"X-User-ID": "user-a"}
        )
        task_page = await client.get(
            "/api/v1/agents/tasks?limit=10", headers={"X-User-ID": "user-a"}
        )
        events = await client.get(
            f"/api/v1/agents/tasks/{task_id}/events?after_sequence=1&limit=2",
            headers={"X-User-ID": "user-a"},
        )
        hidden = await client.get(
            f"/api/v1/agents/tasks/{task_id}", headers={"X-User-ID": "user-b"}
        )

    assert run.status_code == 200
    assert run.headers["x-request-id"] == "agent-request"
    assert run.json()["data"]["status"] == "completed"
    assert run.json()["data"]["final_answer"] == "Agent API 执行完成"
    assert task.json()["data"]["status"] == "completed"
    assert task_page.status_code == 200
    assert task_page.json()["data"]["total"] >= 1
    assert task_page.json()["data"]["items"][0]["id"] == task_id
    assert len(events.json()["data"]["items"]) == 2
    assert events.json()["data"]["items"][0]["sequence"] == 2
    assert hidden.status_code == 404


async def test_agent_stream_emits_ordered_sse_with_task_and_request_id(
    db_session: AsyncSession,
) -> None:
    app, _, _ = make_app(db_session, build_runtime(AgentRouterStub()))
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/agents/run/stream",
            headers={"X-User-ID": "user-a", "X-Request-ID": "stream-request"},
            json={"input": "流式分析", "allowed_tools": []},
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-agent-task-id"]
    assert "event: agent_started\n" in response.text
    assert "event: agent_thinking\n" in response.text
    assert "event: agent_completed\n" in response.text
    assert '"request_id":"stream-request"' in response.text
    assert '"task_id":"' in response.text
    assert "thought" not in response.text


async def test_agent_cancel_is_persisted_and_idempotent(db_session: AsyncSession) -> None:
    router = BlockingAgentRouter()
    runtime = build_runtime(router)
    _, manager, settings = make_app(db_session, runtime)
    service = AgentService(
        session=db_session,
        runtime=runtime,
        manager=manager,
        settings=settings,
    )
    task_id, queue = await service.start_stream(
        user_id="user-a",
        request_id="cancel-request",
        payload=AgentRunRequest(input="等待取消", allowed_tools=[]),
    )
    await router.started.wait()

    task, signalled = await service.cancel(
        task_id=task_id, user_id="user-a", request_id="cancel-request"
    )
    assert signalled is True
    assert task.cancel_requested_at is not None

    background = manager._tasks[task_id]
    await background
    terminal = await service.get_task(task_id, "user-a")
    repeated, repeated_signal = await service.cancel(
        task_id=task_id, user_id="user-a", request_id="cancel-request-2"
    )
    manager.unsubscribe(task_id, queue)

    assert terminal.status == "cancelled"
    assert repeated.status == "cancelled"
    assert repeated_signal is False

