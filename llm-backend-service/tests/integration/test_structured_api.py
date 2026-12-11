from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.session import get_db_session
from app.llm.factory import get_model_router
from app.llm.types import LLMResponse, TokenUsage
from app.main import create_app


class StructuredRouterStub:
    def __init__(self, text: str) -> None:
        self.text = text

    def select_model(self, *, scenario="default", requested_model=None):
        return requested_model or "qwen3:8b"

    async def generate(self, request, **kwargs):
        return LLMResponse(
            text=self.text,
            model="qwen3:8b",
            provider_response_id="structured-api",
            provider_request_id=None,
            usage=TokenUsage(12, 8, 20),
        )


def make_app(session: AsyncSession, text: str):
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
    app.dependency_overrides[get_model_router] = lambda: StructuredRouterStub(text)
    return app


async def test_structured_chat_api_returns_validated_object_and_history(
    db_session: AsyncSession,
) -> None:
    app = make_app(
        db_session,
        '{"order_count":80,"total_amount":12000.5,'
        '"risk_level":"medium","analysis":"金额集中度需要关注"}',
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/api/v1/conversations",
            headers={"X-User-ID": "user-a"},
            json={"title": "structured api"},
        )
        conversation_id = created.json()["data"]["id"]
        response = await client.post(
            "/api/v1/chat/structured",
            headers={"X-User-ID": "user-a"},
            json={
                "conversation_id": conversation_id,
                "message": "分析 80 笔、总额 12000.5 元的订单",
            },
        )
        detail = await client.get(
            f"/api/v1/conversations/{conversation_id}",
            headers={"X-User-ID": "user-a"},
        )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["schema_name"] == "order_analysis"
    assert data["output"] == {
        "order_count": 80,
        "total_amount": 12000.5,
        "risk_level": "medium",
        "analysis": "金额集中度需要关注",
    }
    assert data["usage"]["total_tokens"] == 20
    assert [item["message_type"] for item in detail.json()["data"]["messages"]] == [
        "structured_input",
        "structured",
    ]


async def test_structured_chat_api_returns_stable_parse_error(
    db_session: AsyncSession,
) -> None:
    app = make_app(db_session, "invalid")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/api/v1/conversations",
            headers={"X-User-ID": "user-a"},
            json={},
        )
        response = await client.post(
            "/api/v1/chat/structured",
            headers={"X-User-ID": "user-a"},
            json={
                "conversation_id": created.json()["data"]["id"],
                "message": "分析订单",
            },
        )

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "STRUCTURED_OUTPUT_INVALID_JSON"
