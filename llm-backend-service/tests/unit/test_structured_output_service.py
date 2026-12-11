import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.llm.exceptions import ProviderRefusalError
from app.llm.types import GenerationRequest, LLMResponse, TokenUsage
from app.models.llm_request_log import LLMRequestLog
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository
from app.schemas.structured import RiskLevel, StructuredChatRequest
from app.services.chat_service import ChatService
from app.services.structured_output_service import StructuredOutputService


class StructuredRouter:
    def __init__(self, text: str = "", error: Exception | None = None) -> None:
        self.text = text
        self.error = error
        self.requests: list[GenerationRequest] = []

    def select_model(self, *, scenario="default", requested_model=None):
        return requested_model or "qwen3:8b"

    async def generate(self, request: GenerationRequest, **kwargs) -> LLMResponse:
        self.requests.append(request)
        if self.error:
            raise self.error
        return LLMResponse(
            text=self.text,
            model="qwen3:8b",
            provider_response_id="structured-response",
            provider_request_id=None,
            usage=TokenUsage(20, 10, 30),
        )


def settings() -> Settings:
    return Settings(
        app_env="test",
        chat_context_token_budget=1_000,
        structured_default_system_prompt="只输出订单分析 JSON",
        _env_file=None,
    )


async def create_conversation(session: AsyncSession, user_id: str = "user-a"):
    item = await ConversationRepository(session).create(user_id=user_id, title="Structured")
    await session.commit()
    return item


def service(session: AsyncSession, router: StructuredRouter) -> StructuredOutputService:
    chat = ChatService(
        session=session,
        router=router,  # type: ignore[arg-type]
        settings=settings(),
    )
    return StructuredOutputService(chat=chat, router=router)  # type: ignore[arg-type]


async def test_structured_service_parses_persists_and_records_usage(
    db_session: AsyncSession,
) -> None:
    conversation = await create_conversation(db_session)
    router = StructuredRouter(
        '{"order_count":2932,"total_amount":17399.32,'
        '"risk_level":"low","analysis":"订单和对账状态正常"}'
    )

    result = await service(db_session, router).send(
        user_id="user-a",
        request=StructuredChatRequest(
            conversation_id=conversation.id,
            message="分析 2932 笔、总额 17399.32 元的订单",
        ),
    )

    messages = await MessageRepository(db_session).list_for_conversation(conversation.id)
    logs = list((await db_session.execute(select(LLMRequestLog))).scalars())
    assert result.output.risk_level is RiskLevel.LOW
    assert result.output.total_amount == 17399.32
    assert result.usage.total_tokens == 30
    assert [item.message_type for item in messages] == [
        "structured_input",
        "structured",
    ]
    assert messages[-1].content["schema"] == "order_analysis"
    assert messages[-1].content["data"]["order_count"] == 2932
    assert logs[0].status == "completed"
    assert router.requests[0].text_format["strict"] is True
    assert router.requests[0].instructions == "只输出订单分析 JSON"


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", "STRUCTURED_OUTPUT_EMPTY"),
        ("not-json", "STRUCTURED_OUTPUT_INVALID_JSON"),
        (
            '{"order_count":"bad","total_amount":1,'
            '"risk_level":"low","analysis":"x"}',
            "STRUCTURED_OUTPUT_VALIDATION_ERROR",
        ),
    ],
)
async def test_structured_service_normalizes_invalid_outputs_and_logs_failure(
    db_session: AsyncSession,
    text: str,
    code: str,
) -> None:
    conversation = await create_conversation(db_session)
    router = StructuredRouter(text)

    with pytest.raises(AppError) as captured:
        await service(db_session, router).send(
            user_id="user-a",
            request=StructuredChatRequest(
                conversation_id=conversation.id,
                message="分析订单",
            ),
        )

    logs = list((await db_session.execute(select(LLMRequestLog))).scalars())
    messages = await MessageRepository(db_session).list_for_conversation(conversation.id)
    assert captured.value.code == code
    assert captured.value.status_code == 502
    assert logs[0].status == "invalid_output"
    assert logs[0].error_message == code
    assert [item.message_type for item in messages] == ["structured_input"]


async def test_structured_service_handles_provider_refusal_and_user_isolation(
    db_session: AsyncSession,
) -> None:
    conversation = await create_conversation(db_session)
    refused = StructuredRouter(error=ProviderRefusalError("refused"))

    with pytest.raises(AppError) as captured:
        await service(db_session, refused).send(
            user_id="user-a",
            request=StructuredChatRequest(
                conversation_id=conversation.id,
                message="分析订单",
            ),
        )
    assert captured.value.details["provider_code"] == "PROVIDER_REFUSAL"

    with pytest.raises(AppError) as hidden:
        await service(db_session, StructuredRouter("{}")).send(
            user_id="user-b",
            request=StructuredChatRequest(
                conversation_id=conversation.id,
                message="分析订单",
            ),
        )
    assert hidden.value.status_code == 404
