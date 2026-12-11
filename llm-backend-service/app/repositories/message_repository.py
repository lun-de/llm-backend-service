"""消息 Repository：负责消息创建、历史查询、最近消息和计数。"""

from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.message import Message


class MessageRepository:
    """封装 Message SQL，调用方不需要了解 SQLAlchemy 查询细节。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        conversation_id: UUID,
        role: str,
        content: dict[str, Any],
        message_type: str = "text",
        token_count: int | None = None,
    ) -> Message:
        message = Message(
            conversation_id=conversation_id,
            role=role,
            content=content,
            message_type=message_type,
            token_count=token_count,
        )
        self.session.add(message)
        await self.session.flush()
        await self.session.refresh(message)
        return message

    async def list_for_conversation(self, conversation_id: UUID) -> list[Message]:
        result = await self.session.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.asc(), Message.id.asc())
        )
        return list(result.scalars())

    async def list_recent(self, conversation_id: UUID, *, limit: int) -> list[Message]:
        """数据库倒序限量读取后恢复为时间正序，避免加载全部历史。"""

        result = await self.session.execute(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit)
        )
        return list(reversed(list(result.scalars())))

    async def list_recent_text(self, conversation_id: UUID, *, limit: int) -> list[Message]:
        """只读取普通文本消息，避免工具审计消息污染下一次聊天上下文。"""

        result = await self.session.execute(
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.message_type == "text",
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit)
        )
        return list(reversed(list(result.scalars())))

    async def count_for_conversation(self, conversation_id: UUID) -> int:
        result = await self.session.execute(
            select(func.count(Message.id)).where(Message.conversation_id == conversation_id)
        )
        return int(result.scalar_one())

    async def count_text_for_conversation(self, conversation_id: UUID) -> int:
        """统计可进入普通模型上下文的文本消息数量。"""

        result = await self.session.execute(
            select(func.count(Message.id)).where(
                Message.conversation_id == conversation_id,
                Message.message_type == "text",
            )
        )
        return int(result.scalar_one())
