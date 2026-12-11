"""会话管理 Controller：校验 HTTP 输入后把业务交给 ConversationService。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.response import success
from app.core.security import get_current_user_id
from app.db.session import get_db_session
from app.schemas.conversation import ConversationCreate
from app.services.conversation_service import ConversationService

router = APIRouter(prefix="/conversations", tags=["conversations"])


def get_conversation_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ConversationService:
    """为当前请求创建共享同一数据库 Session 的会话服务。"""

    return ConversationService(session)


@router.post("")
async def create_conversation(
    payload: ConversationCreate,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[ConversationService, Depends(get_conversation_service)],
) -> dict:
    """为当前开发用户创建一个空会话。"""

    conversation = await service.create(user_id=user_id, title=payload.title)
    return success(conversation.model_dump(mode="json"))


@router.get("")
async def list_conversations(
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[ConversationService, Depends(get_conversation_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    """分页查询当前用户自己的会话，绝不返回其他用户数据。"""

    result = await service.list(user_id=user_id, limit=limit, offset=offset)
    return success(result.model_dump(mode="json"))


@router.get("/{conversation_id}")
async def get_conversation(
    conversation_id: UUID,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[ConversationService, Depends(get_conversation_service)],
) -> dict:
    """读取会话及按时间排序的完整消息历史。"""

    conversation = await service.get(conversation_id=conversation_id, user_id=user_id)
    return success(conversation.model_dump(mode="json"))


@router.delete("/{conversation_id}")
async def delete_conversation(
    conversation_id: UUID,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[ConversationService, Depends(get_conversation_service)],
) -> dict:
    """删除当前用户的会话，数据库外键会级联删除消息。"""

    await service.delete(conversation_id=conversation_id, user_id=user_id)
    return success({"deleted": True, "conversation_id": str(conversation_id)})
