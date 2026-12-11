"""聊天 Controller：提供普通 JSON 与 SSE 流式两种传输协议。"""

import json
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.response import success
from app.core.security import get_current_user_id
from app.db.session import get_db_session
from app.llm.factory import get_model_router
from app.llm.model_router import ModelRouter
from app.schemas.chat import ChatRequest
from app.schemas.structured import StructuredChatRequest
from app.services.chat_service import ChatService, ChatStreamEvent
from app.services.structured_output_service import StructuredOutputService
from app.services.tool_service import ToolService
from app.tools.factory import get_tool_registry
from app.tools.registry import ToolRegistry

router = APIRouter(prefix="/chat", tags=["chat"])


def get_chat_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    model_router: Annotated[ModelRouter, Depends(get_model_router)],
) -> ChatService:
    """组合请求级数据库 Session、进程级 ModelRouter 和应用配置。"""

    return ChatService(
        session=session,
        router=model_router,
        settings=request.app.state.settings,
    )


def get_tool_service(
    chat_service: Annotated[ChatService, Depends(get_chat_service)],
    model_router: Annotated[ModelRouter, Depends(get_model_router)],
    tool_registry: Annotated[ToolRegistry, Depends(get_tool_registry)],
) -> ToolService:
    """装配工具增强聊天服务，复用同一个 ChatService 与数据库事务。"""

    return ToolService(
        chat=chat_service,
        router=model_router,
        registry=tool_registry,
    )


def get_structured_output_service(
    chat_service: Annotated[ChatService, Depends(get_chat_service)],
    model_router: Annotated[ModelRouter, Depends(get_model_router)],
) -> StructuredOutputService:
    """装配独立的结构化输出服务，并复用请求级 ChatService。"""

    return StructuredOutputService(chat=chat_service, router=model_router)


def encode_sse(event: ChatStreamEvent) -> str:
    """把领域流事件编码为合法 SSE 帧，每个事件以两个换行结束。"""

    data = json.dumps(event.data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event.event}\ndata: {data}\n\n"


@router.post("")
async def chat(
    payload: ChatRequest,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[ChatService, Depends(get_chat_service)],
) -> dict:
    """执行一次非流式多轮对话，并在成功后返回完整助手消息。"""

    result = await service.send(user_id=user_id, request=payload)
    return success(result.model_dump(mode="json"))


@router.post("/stream")
async def stream_chat(
    payload: ChatRequest,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[ChatService, Depends(get_chat_service)],
) -> StreamingResponse:
    """建立 SSE 响应；流建立后的业务错误通过 `error` 事件表达。"""

    events = await service.stream(user_id=user_id, request=payload)

    async def body() -> AsyncIterator[str]:
        async for event in events:
            yield encode_sse(event)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/tool")
async def tool_chat(
    payload: ChatRequest,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[ToolService, Depends(get_tool_service)],
) -> dict:
    """允许模型调用后端白名单工具，并返回最终总结和执行明细。"""

    result = await service.send(user_id=user_id, request=payload)
    return success(result.model_dump(mode="json"))


@router.post("/structured")
async def structured_chat(
    payload: StructuredChatRequest,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[
        StructuredOutputService,
        Depends(get_structured_output_service),
    ],
) -> dict:
    """生成并校验严格的 OrderAnalysis，不返回自由格式文本。"""

    result = await service.send(user_id=user_id, request=payload)
    return success(result.model_dump(mode="json"))
