from collections.abc import AsyncIterator

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.session import get_db_session
from app.llm.factory import get_model_router
from app.llm.types import GenerationRequest, LLMResponse, StreamEvent, StreamEventType, TokenUsage
from app.main import create_app


class APIRouterStub:
    def select_model(self, *, scenario: str = "default", requested_model: str | None = None) -> str:
        return requested_model or "test-model"

    async def generate(self, request: GenerationRequest, **_: object) -> LLMResponse:
        return self._response("API answer")

    async def _events(self) -> AsyncIterator[StreamEvent]:
        yield StreamEvent(StreamEventType.START, response_id="response-id")
        yield StreamEvent(StreamEventType.TEXT_DELTA, delta="API ")
        yield StreamEvent(StreamEventType.TEXT_DELTA, delta="answer")
        yield StreamEvent(StreamEventType.COMPLETED, response=self._response("API answer"))

    def stream(self, request: GenerationRequest, **_: object) -> AsyncIterator[StreamEvent]:
        return self._events()

    @staticmethod
    def _response(text: str) -> LLMResponse:
        return LLMResponse(
            text=text,
            model="test-model",
            provider_response_id="response-id",
            provider_request_id="provider-request-id",
            usage=TokenUsage(input_tokens=4, output_tokens=2, total_tokens=6),
        )


def make_app(session: AsyncSession):
    app = create_app(
        Settings(
            app_env="test",
            chat_context_token_budget=1_000,
            chat_default_system_prompt="system",
        )
    )

    async def override_session():
        yield session

    app.dependency_overrides[get_db_session] = override_session
    app.dependency_overrides[get_model_router] = lambda: APIRouterStub()
    return app


async def test_conversation_chat_and_user_isolation_api(db_session: AsyncSession) -> None:
    app = make_app(db_session)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/api/v1/conversations",
            headers={"X-User-ID": "user-a"},
            json={"title": "API chat"},
        )
        conversation_id = created.json()["data"]["id"]

        other_list = await client.get(
            "/api/v1/conversations", headers={"X-User-ID": "user-b"}
        )
        hidden = await client.get(
            f"/api/v1/conversations/{conversation_id}",
            headers={"X-User-ID": "user-b"},
        )
        chat = await client.post(
            "/api/v1/chat",
            headers={"X-User-ID": "user-a"},
            json={"conversation_id": conversation_id, "message": "hello"},
        )
        detail = await client.get(
            f"/api/v1/conversations/{conversation_id}",
            headers={"X-User-ID": "user-a"},
        )
        deleted = await client.delete(
            f"/api/v1/conversations/{conversation_id}",
            headers={"X-User-ID": "user-a"},
        )
        missing = await client.get(
            f"/api/v1/conversations/{conversation_id}",
            headers={"X-User-ID": "user-a"},
        )

    assert created.status_code == 200
    assert other_list.json()["data"]["items"] == []
    assert hidden.status_code == 404
    assert chat.status_code == 200
    assert chat.json()["data"]["content"] == "API answer"
    assert [item["role"] for item in detail.json()["data"]["messages"]] == [
        "user",
        "assistant",
    ]
    assert deleted.json()["data"]["deleted"] is True
    assert missing.status_code == 404


async def test_streaming_chat_uses_valid_sse_events(db_session: AsyncSession) -> None:
    app = make_app(db_session)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/api/v1/conversations",
            headers={"X-User-ID": "user-a"},
            json={},
        )
        response = await client.post(
            "/api/v1/chat/stream",
            headers={"X-User-ID": "user-a"},
            json={
                "conversation_id": created.json()["data"]["id"],
                "message": "hello",
            },
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "event: message_start\n" in response.text
    assert response.text.count("event: content_delta\n") == 2
    assert "event: message_end\n" in response.text
    assert "event: error\n" not in response.text
