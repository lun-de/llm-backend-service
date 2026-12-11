from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.llm.exceptions import ProviderTimeoutError
from app.llm.types import (
    GenerationRequest,
    LLMResponse,
    StreamEvent,
    StreamEventType,
    TokenUsage,
)
from app.models.llm_request_log import LLMRequestLog
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository
from app.schemas.chat import ChatRequest
from app.services.chat_service import ChatService


class FakeRouter:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.requests: list[GenerationRequest] = []

    def select_model(self, *, scenario: str = "default", requested_model: str | None = None) -> str:
        return requested_model or "test-model"

    async def generate(self, request: GenerationRequest, **_: object) -> LLMResponse:
        self.requests.append(request)
        if self.fail:
            raise ProviderTimeoutError("timeout")
        return response("answer")

    async def _stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
        self.requests.append(request)
        if self.fail:
            raise ProviderTimeoutError("timeout")
        yield StreamEvent(StreamEventType.START, response_id="resp-1")
        yield StreamEvent(StreamEventType.TEXT_DELTA, delta="ans")
        yield StreamEvent(StreamEventType.TEXT_DELTA, delta="wer")
        yield StreamEvent(StreamEventType.COMPLETED, response=response("answer"))

    def stream(self, request: GenerationRequest, **_: object) -> AsyncIterator[StreamEvent]:
        return self._stream(request)


def response(text: str) -> LLMResponse:
    return LLMResponse(
        text=text,
        model="test-model",
        provider_response_id="resp-1",
        provider_request_id="req-1",
        usage=TokenUsage(input_tokens=10, output_tokens=2, total_tokens=12),
    )


def settings() -> Settings:
    return Settings(
        app_env="test",
        chat_context_max_turns=5,
        chat_context_token_budget=1000,
        chat_default_system_prompt="system",
    )


async def create_conversation(session: AsyncSession, user_id: str = "user-a"):
    conversation = await ConversationRepository(session).create(user_id=user_id, title="Chat")
    await session.commit()
    return conversation


async def test_chat_persists_multi_turn_messages_and_usage(db_session: AsyncSession) -> None:
    conversation = await create_conversation(db_session)
    router = FakeRouter()
    service = ChatService(session=db_session, router=router, settings=settings())  # type: ignore[arg-type]

    first = await service.send(
        user_id="user-a",
        request=ChatRequest(conversation_id=conversation.id, message="hello"),
    )
    second = await service.send(
        user_id="user-a",
        request=ChatRequest(conversation_id=conversation.id, message="again"),
    )

    messages = await MessageRepository(db_session).list_for_conversation(conversation.id)
    logs = list((await db_session.execute(select(LLMRequestLog))).scalars())
    assert [item.role for item in messages] == ["user", "assistant", "user", "assistant"]
    assert [item["content"] for item in router.requests[1].input] == ["hello", "answer", "again"]
    assert first.content == second.content == "answer"
    assert len(logs) == 2
    assert logs[0].total_tokens == 12


async def test_chat_hides_other_users_conversation(db_session: AsyncSession) -> None:
    conversation = await create_conversation(db_session, "user-a")
    service = ChatService(session=db_session, router=FakeRouter(), settings=settings())  # type: ignore[arg-type]

    with pytest.raises(AppError) as captured:
        await service.send(
            user_id="user-b",
            request=ChatRequest(conversation_id=conversation.id, message="hello"),
        )

    assert captured.value.status_code == 404


async def test_chat_stream_emits_protocol_and_persists_completion(db_session: AsyncSession) -> None:
    conversation = await create_conversation(db_session)
    service = ChatService(session=db_session, router=FakeRouter(), settings=settings())  # type: ignore[arg-type]
    stream = await service.stream(
        user_id="user-a",
        request=ChatRequest(conversation_id=conversation.id, message="hello"),
    )

    events = [event async for event in stream]

    assert [event.event for event in events] == [
        "message_start",
        "content_delta",
        "content_delta",
        "message_end",
    ]
    assert events[-1].data["content"] == "answer"
    assert len(await MessageRepository(db_session).list_for_conversation(conversation.id)) == 2


async def test_chat_provider_failure_is_logged_and_normalized(db_session: AsyncSession) -> None:
    conversation = await create_conversation(db_session)
    service = ChatService(
        session=db_session,
        router=FakeRouter(fail=True),  # type: ignore[arg-type]
        settings=settings(),
    )

    with pytest.raises(AppError) as captured:
        await service.send(
            user_id="user-a",
            request=ChatRequest(conversation_id=conversation.id, message="hello"),
        )

    logs = list((await db_session.execute(select(LLMRequestLog))).scalars())
    messages = await MessageRepository(db_session).list_for_conversation(conversation.id)
    assert captured.value.status_code == 503
    assert [item.role for item in messages] == ["user"]
    assert logs[0].status == "failed"
    assert "PROVIDER_TIMEOUT" in (logs[0].error_message or "")


async def test_chat_stream_failure_emits_error_without_partial_assistant(
    db_session: AsyncSession,
) -> None:
    conversation = await create_conversation(db_session)
    service = ChatService(
        session=db_session,
        router=FakeRouter(fail=True),  # type: ignore[arg-type]
        settings=settings(),
    )
    stream = await service.stream(
        user_id="user-a",
        request=ChatRequest(conversation_id=conversation.id, message="hello"),
    )

    events = [event async for event in stream]

    messages = await MessageRepository(db_session).list_for_conversation(conversation.id)
    assert [event.event for event in events] == ["message_start", "error"]
    assert events[-1].data["code"] == "CHAT_PROVIDER_ERROR"
    assert [item.role for item in messages] == ["user"]
