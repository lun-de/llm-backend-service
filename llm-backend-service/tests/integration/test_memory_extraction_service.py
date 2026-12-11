"""Memory Extraction 应用服务的来源归属和消息加载测试。"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.memory.extraction.schemas import ExtractionResult
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository
from app.services.memory_extraction_service import MemoryExtractionService


class CapturingExtractor:
    def __init__(self) -> None:
        self.requests = []

    async def extract(self, request):
        self.requests.append(request)
        return ExtractionResult(
            conversation_id=request.conversation_id,
            candidates=(),
        )


def settings() -> Settings:
    return Settings(app_env="test", memory_extraction_max_messages=3, _env_file=None)


async def test_service_loads_owned_recent_text_messages(db_session: AsyncSession) -> None:
    conversations = ConversationRepository(db_session)
    messages = MessageRepository(db_session)
    conversation = await conversations.create(user_id="user-a", title="Memory")
    first = await messages.create(
        conversation_id=conversation.id,
        role="user",
        content={"type": "text", "text": "较早消息"},
    )
    assistant = await messages.create(
        conversation_id=conversation.id,
        role="assistant",
        content={"type": "text", "text": "助手回复"},
    )
    latest = await messages.create(
        conversation_id=conversation.id,
        role="user",
        content={"type": "text", "text": "请记住我偏好中文"},
    )
    # 非 text 消息不能进入 Memory 提取上下文。
    await messages.create(
        conversation_id=conversation.id,
        role="assistant",
        content={"type": "structured", "data": {}},
        message_type="structured",
    )
    await db_session.commit()
    extractor = CapturingExtractor()
    service = MemoryExtractionService(
        session=db_session,
        extractor=extractor,  # type: ignore[arg-type]
        settings=settings(),
    )

    result = await service.extract_conversation(
        user_id="user-a", conversation_id=conversation.id
    )

    assert result.candidates == ()
    assert len(extractor.requests) == 1
    loaded = extractor.requests[0]
    assert [item.message_id for item in loaded.messages] == [
        first.id,
        # 中间 assistant 保持时间顺序，用于理解纠正和上下文。
        assistant.id,
        latest.id,
    ]
    assert [item.content for item in loaded.messages] == [
        "较早消息",
        "助手回复",
        "请记住我偏好中文",
    ]
    assert loaded.user_id == "user-a"


async def test_service_hides_other_users_conversation(db_session: AsyncSession) -> None:
    conversation = await ConversationRepository(db_session).create(
        user_id="user-a", title="Private"
    )
    await db_session.commit()
    service = MemoryExtractionService(
        session=db_session,
        extractor=CapturingExtractor(),  # type: ignore[arg-type]
        settings=settings(),
    )

    with pytest.raises(AppError) as captured:
        await service.extract_conversation(
            user_id="user-b", conversation_id=conversation.id
        )

    assert captured.value.code == "CONVERSATION_NOT_FOUND"
    assert captured.value.status_code == 404


async def test_service_returns_empty_without_user_text(db_session: AsyncSession) -> None:
    conversations = ConversationRepository(db_session)
    messages = MessageRepository(db_session)
    conversation = await conversations.create(user_id="user-a", title="No user text")
    await messages.create(
        conversation_id=conversation.id,
        role="assistant",
        content={"type": "text", "text": "只有助手消息"},
    )
    await db_session.commit()
    extractor = CapturingExtractor()
    service = MemoryExtractionService(
        session=db_session,
        extractor=extractor,  # type: ignore[arg-type]
        settings=settings(),
    )

    result = await service.extract_conversation(
        user_id="user-a", conversation_id=conversation.id
    )

    assert result.candidates == ()
    assert extractor.requests == []
