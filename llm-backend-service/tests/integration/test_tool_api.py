from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.session import get_db_session
from app.llm.factory import get_model_router
from app.llm.types import LLMResponse, TokenUsage, ToolCall
from app.main import create_app


class ToolRouterStub:
    def __init__(self) -> None:
        self.calls = 0

    def select_model(self, *, scenario="default", requested_model=None):
        return requested_model or "qwen3:8b"

    async def generate(self, request, **kwargs):
        self.calls += 1
        if self.calls == 1:
            call = ToolCall(
                call_id="api-call",
                name="query_order_count",
                arguments='{"date":"2026-11-12"}',
            )
            return LLMResponse(
                text="",
                model="qwen3:8b",
                provider_response_id="r1",
                provider_request_id=None,
                usage=TokenUsage(3, 1, 4),
                tool_calls=(call,),
                output_items=(
                    {
                        "type": "function_call",
                        "call_id": call.call_id,
                        "name": call.name,
                        "arguments": call.arguments,
                    },
                ),
            )
        return LLMResponse(
            text="API 工具查询完成",
            model="qwen3:8b",
            provider_response_id="r2",
            provider_request_id=None,
            usage=TokenUsage(5, 2, 7),
        )


def make_app(session: AsyncSession):
    app = create_app(
        Settings(
            app_env="test",
            chat_context_token_budget=1_000,
            _env_file=None,
        )
    )

    async def override_session():
        yield session

    app.dependency_overrides[get_db_session] = override_session
    app.dependency_overrides[get_model_router] = lambda: ToolRouterStub()
    return app


async def test_tool_catalog_and_tool_chat_api(db_session: AsyncSession) -> None:
    app = make_app(db_session)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        catalog = await client.get("/api/v1/tools", headers={"X-User-ID": "user-a"})
        created = await client.post(
            "/api/v1/conversations",
            headers={"X-User-ID": "user-a"},
            json={"title": "tool api"},
        )
        conversation_id = created.json()["data"]["id"]
        result = await client.post(
            "/api/v1/chat/tool",
            headers={"X-User-ID": "user-a"},
            json={"conversation_id": conversation_id, "message": "查询订单数"},
        )
        hidden = await client.post(
            "/api/v1/chat/tool",
            headers={"X-User-ID": "user-b"},
            json={"conversation_id": conversation_id, "message": "查询订单数"},
        )
        detail = await client.get(
            f"/api/v1/conversations/{conversation_id}",
            headers={"X-User-ID": "user-a"},
        )

    assert catalog.status_code == 200
    assert {item["name"] for item in catalog.json()["data"]["items"]} == {
        "query_order_count",
        "query_order_amount",
        "query_reconciliation_status",
        "knowledge_search",
    }
    assert result.status_code == 200
    assert result.json()["data"]["content"] == "API 工具查询完成"
    assert result.json()["data"]["usage"]["total_tokens"] == 11
    assert result.json()["data"]["tool_executions"][0]["call_id"] == "api-call"
    assert hidden.status_code == 404
    assert [item["message_type"] for item in detail.json()["data"]["messages"]] == [
        "text",
        "tool_call",
        "tool_result",
        "text",
    ]
