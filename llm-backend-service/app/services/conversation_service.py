"""会话业务服务：处理生命周期、用户所有权与事务边界。"""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.models.conversation import Conversation
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository
from app.schemas.conversation import (
    ConversationDetail,
    ConversationList,
    ConversationView,
    MessageView,
)


class ConversationService:
    """连接 Controller 与 Repository，并统一会话不存在时的行为。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.conversations = ConversationRepository(session)
        self.messages = MessageRepository(session)

    async def require_owned(self, conversation_id: UUID, user_id: str) -> Conversation:
        conversation = await self.conversations.get_for_user(conversation_id, user_id)
        if conversation is None:
            # “不存在”和“属于其他用户”统一返回 404，避免攻击者枚举会话 ID。
            raise AppError("CONVERSATION_NOT_FOUND", "Conversation not found", status_code=404)
        return conversation

    async def create(self, *, user_id: str, title: str) -> ConversationView:
        normalized = title.strip()
        if not normalized:
            raise AppError("INVALID_TITLE", "Conversation title cannot be blank", status_code=400)
        conversation = await self.conversations.create(user_id=user_id, title=normalized)
        await self.session.commit()
        return ConversationView.model_validate(conversation)

    async def list(
        self, *, user_id: str, limit: int, offset: int
    ) -> ConversationList:
        conversations = await self.conversations.list_for_user(
            user_id, limit=limit, offset=offset
        )
        return ConversationList(
            items=[ConversationView.model_validate(item) for item in conversations],
            limit=limit,
            offset=offset,
        )

    async def get(self, *, conversation_id: UUID, user_id: str) -> ConversationDetail:
        conversation = await self.require_owned(conversation_id, user_id)
        messages = await self.messages.list_for_conversation(conversation_id)
        return ConversationDetail(
            **ConversationView.model_validate(conversation).model_dump(),
            messages=[MessageView.model_validate(message) for message in messages],
        )

    async def delete(self, *, conversation_id: UUID, user_id: str) -> None:
        deleted = await self.conversations.delete_for_user(conversation_id, user_id)
        if not deleted:
            await self.session.rollback()
            raise AppError("CONVERSATION_NOT_FOUND", "Conversation not found", status_code=404)
        await self.session.commit()
