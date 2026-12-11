"""会话 API 的请求与响应 Schema。"""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ConversationCreate(BaseModel):
    """创建会话请求。"""

    title: str = Field(default="New conversation", min_length=1, max_length=255)


class MessageView(BaseModel):
    """对外返回的单条历史消息。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    role: str
    content: dict[str, Any]
    message_type: str
    token_count: int | None
    created_at: datetime


class ConversationView(BaseModel):
    """会话列表使用的轻量视图，不加载消息。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ConversationDetail(ConversationView):
    """会话详情，在基础信息上附加完整消息列表。"""

    messages: list[MessageView]


class ConversationList(BaseModel):
    """带分页参数的会话列表响应。"""

    items: list[ConversationView]
    limit: int
    offset: int
