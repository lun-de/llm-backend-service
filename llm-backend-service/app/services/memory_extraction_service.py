"""Memory Extraction 应用服务：校验会话归属并加载可信来源消息。"""

from datetime import UTC
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.memory.extraction import (
    ExtractionInput,
    ExtractionMessage,
    ExtractionPolicy,
    ExtractionResult,
    MemoryExtractor,
)
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository
from app.services.context_service import ContextService


class MemoryExtractionService:
    """未来 API/Hook 应使用本服务，不能直接信任客户端提交的消息和 user_id。"""

    def __init__(
        self,
        *,
        session: AsyncSession,
        extractor: MemoryExtractor,
        settings: Settings,
    ) -> None:
        self.session = session
        self.extractor = extractor
        self.settings = settings
        self.conversations = ConversationRepository(session)
        self.messages = MessageRepository(session)

    async def extract_conversation(
        self,
        *,
        user_id: str,
        conversation_id: UUID,
        policy: ExtractionPolicy | None = None,
        model: str | None = None,
    ) -> ExtractionResult:
        """只从当前用户拥有的会话加载最近文本消息并提取候选。"""

        conversation = await self.conversations.get_for_user(conversation_id, user_id)
        if conversation is None:
            # 不区分不存在和属于其他用户，避免枚举 Conversation。
            raise AppError(
                "CONVERSATION_NOT_FOUND", "Conversation not found", status_code=404
            )
        effective_policy = policy or ExtractionPolicy(
            max_messages=self.settings.memory_extraction_max_messages,
            max_candidates=self.settings.memory_extraction_max_candidates,
            max_input_chars=self.settings.memory_extraction_max_input_chars,
        )
        rows = await self.messages.list_recent_text(
            conversation_id,
            limit=min(
                effective_policy.max_messages,
                self.settings.memory_extraction_max_messages,
            ),
        )
        extraction_messages = tuple(
            ExtractionMessage(
                message_id=row.id,
                role=row.role,
                content=ContextService.message_text(row),
                # SQLite 测试会丢失 timezone 标记；数据库时间按 UTC 写入。
                created_at=(
                    row.created_at
                    if row.created_at.tzinfo is not None
                    else row.created_at.replace(tzinfo=UTC)
                ),
            )
            for row in rows
            if row.role in {"user", "assistant"} and ContextService.message_text(row).strip()
        )
        if not any(item.role == "user" for item in extraction_messages):
            return ExtractionResult(
                conversation_id=conversation_id,
                candidates=(),
            )
        return await self.extractor.extract(
            ExtractionInput(
                user_id=user_id,
                conversation_id=conversation_id,
                messages=extraction_messages,
                policy=effective_policy,
                model=model,
            )
        )
