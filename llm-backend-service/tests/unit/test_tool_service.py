from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.llm.types import GenerationRequest, LLMResponse, TokenUsage, ToolCall
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository
from app.schemas.chat import ChatRequest
from app.services.chat_service import ChatService
from app.services.tool_service import ToolService
from app.tools.factory import get_tool_registry


class SequenceRouter:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self.responses = list(responses)
        self.requests: list[GenerationRequest] = []

    def select_model(self, *, scenario="default", requested_model=None):
        return requested_model or "qwen3:8b"

    async def generate(self, request: GenerationRequest, **kwargs) -> LLMResponse:
        self.requests.append(request)
        return self.responses.pop(0)


def model_response(
    *, text: str = "", calls: tuple[ToolCall, ...] = (), response_id: str = "response"
) -> LLMResponse:
    return LLMResponse(
        text=text,
        model="qwen3:8b",
        provider_response_id=response_id,
        provider_request_id=None,
        usage=TokenUsage(2, 1, 3),
        tool_calls=calls,
        output_items=tuple(
            {
                "type": "function_call",
                "call_id": call.call_id,
                "name": call.name,
                "arguments": call.arguments,
            }
            for call in calls
        ),
    )


def tool_settings(**overrides) -> Settings:
    return Settings(
        app_env="test",
        chat_context_token_budget=1_000,
        chat_default_system_prompt="system",
        _env_file=None,
        **overrides,
    )


async def conversation(session: AsyncSession):
    item = await ConversationRepository(session).create(user_id="user-a", title="Tools")
    await session.commit()
    return item


async def test_tool_service_runs_multiple_rounds_and_persists_audit_messages(
    db_session: AsyncSession,
) -> None:
    item = await conversation(db_session)
    first_call = ToolCall(
        call_id="call-count",
        name="query_order_count",
        arguments='{"date":"2026-11-12"}',
    )
    second_call = ToolCall(
        call_id="call-status",
        name="query_reconciliation_status",
        arguments='{"date":"2026-11-12"}',
    )
    router = SequenceRouter(
        [
            model_response(calls=(first_call,), response_id="r1"),
            model_response(calls=(second_call,), response_id="r2"),
            model_response(text="查询完成", response_id="r3"),
        ]
    )
    chat = ChatService(
        session=db_session,
        router=router,  # type: ignore[arg-type]
        settings=tool_settings(),
    )
    service = ToolService(
        chat=chat,
        router=router,  # type: ignore[arg-type]
        registry=get_tool_registry(),
    )

    result = await service.send(
        user_id="user-a",
        request=ChatRequest(conversation_id=item.id, message="查询订单并总结"),
    )

    messages = await MessageRepository(db_session).list_for_conversation(item.id)
    assert result.content == "查询完成"
    assert result.usage.total_tokens == 9
    assert [entry.call_id for entry in result.tool_executions] == [
        "call-count",
        "call-status",
    ]
    assert [message.message_type for message in messages] == [
        "text",
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_result",
        "text",
    ]
    second_input = router.requests[1].input
    assert second_input[-1]["type"] == "function_call_output"
    assert second_input[-1]["call_id"] == "call-count"
    assert router.requests[0].tools
    assert router.requests[0].parallel_tool_calls is True


async def test_tool_service_enforces_call_limit_before_execution(
    db_session: AsyncSession,
) -> None:
    item = await conversation(db_session)
    calls = (
        ToolCall("one", "query_order_count", '{"date":"2026-11-12"}'),
        ToolCall("two", "query_order_amount", '{"date":"2026-11-12"}'),
    )
    router = SequenceRouter([model_response(calls=calls)])
    config = tool_settings(tool_max_calls=1)
    chat = ChatService(
        session=db_session,
        router=router,  # type: ignore[arg-type]
        settings=config,
    )
    service = ToolService(
        chat=chat,
        router=router,  # type: ignore[arg-type]
        registry=get_tool_registry(),
    )

    with pytest.raises(AppError) as captured:
        await service.send(
            user_id="user-a",
            request=ChatRequest(conversation_id=item.id, message="查询"),
        )

    assert captured.value.code == "TOOL_MAX_CALLS_EXCEEDED"
    messages = await MessageRepository(db_session).list_for_conversation(item.id)
    assert [message.message_type for message in messages] == ["text"]


async def test_tool_service_enforces_round_limit_and_keeps_completed_audit(
    db_session: AsyncSession,
) -> None:
    item = await conversation(db_session)
    first = ToolCall("one", "query_order_count", '{"date":"2026-11-12"}')
    second = ToolCall("two", "query_order_amount", '{"date":"2026-11-12"}')
    router = SequenceRouter(
        [
            model_response(calls=(first,), response_id="r1"),
            model_response(calls=(second,), response_id="r2"),
        ]
    )
    config = tool_settings(tool_max_rounds=1)
    chat = ChatService(
        session=db_session,
        router=router,  # type: ignore[arg-type]
        settings=config,
    )
    service = ToolService(
        chat=chat,
        router=router,  # type: ignore[arg-type]
        registry=get_tool_registry(),
    )

    with pytest.raises(AppError) as captured:
        await service.send(
            user_id="user-a",
            request=ChatRequest(conversation_id=item.id, message="连续查询"),
        )

    assert captured.value.code == "TOOL_MAX_ROUNDS_EXCEEDED"
    messages = await MessageRepository(db_session).list_for_conversation(item.id)
    assert [message.message_type for message in messages] == [
        "text",
        "tool_call",
        "tool_result",
    ]


async def test_tool_service_hides_other_users_conversation(db_session: AsyncSession) -> None:
    item = await conversation(db_session)
    router = SequenceRouter([model_response(text="不会调用")])
    chat = ChatService(
        session=db_session,
        router=router,  # type: ignore[arg-type]
        settings=tool_settings(),
    )
    service = ToolService(
        chat=chat,
        router=router,  # type: ignore[arg-type]
        registry=get_tool_registry(),
    )

    with pytest.raises(AppError) as captured:
        await service.send(
            user_id="user-b",
            request=ChatRequest(conversation_id=item.id, message="查询"),
        )

    assert captured.value.status_code == 404
