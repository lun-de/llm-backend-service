"""Agent Controller：只处理 HTTP/SSE 协议，业务编排交给 AgentService。"""

import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.factory import get_agent_runtime
from app.api.response import success
from app.security.context import SecurityContext
from app.security.dependencies import get_authorized_security_context as get_security_context
from app.db.session import get_db_session
from app.schemas.agent import (
    AgentCancelResult,
    AgentEventPage,
    AgentEventView,
    AgentRunRequest,
    AgentRunResult,
    AgentTaskView,
    AgentTaskPage,
)
from app.services.agent_service import AgentService, AgentTaskManager

router = APIRouter(prefix="/agents", tags=["agents"])


def get_agent_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AgentService:
    """组合请求级查询 Session 与进程级 Runtime/后台任务管理器。"""

    return AgentService(
        session=session,
        runtime=get_agent_runtime(),
        manager=request.app.state.agent_task_manager,
        settings=request.app.state.settings,
    )


def _request_id(request: Request) -> str:
    return str(request.state.request_id)


def encode_agent_sse(event) -> str:
    """编码标准 SSE 帧；事件本身已经经过领域校验与持久化脱敏。"""

    payload = {
        "event_id": str(event.event_id),
        "task_id": str(event.task_id),
        "request_id": event.request_id,
        "type": event.type.value,
        "sequence": event.sequence,
        "step_number": event.step_number,
        "summary": event.summary,
        "tool_call_id": event.tool_call_id,
        "tool_name": event.tool_name,
        "data": event.data,
        "created_at": event.created_at.isoformat(),
    }
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event.sequence}\nevent: {event.type.value}\ndata: {data}\n\n"


@router.post("/run", summary="执行 Agent 并等待终态")
async def run_agent(
    payload: AgentRunRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[AgentService, Depends(get_agent_service)],
) -> dict:
    result = await service.run(
        user_id=security.user_id, request_id=_request_id(request), payload=payload,
        security_context=security,
    )
    return success(AgentRunResult.from_result(result).model_dump(mode="json"))


@router.post("/run/stream", summary="执行 Agent 并实时推送安全事件")
async def stream_agent(
    payload: AgentRunRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[AgentService, Depends(get_agent_service)],
) -> StreamingResponse:
    task_id, queue = await service.start_stream(
        user_id=security.user_id, request_id=_request_id(request), payload=payload,
        security_context=security,
    )

    async def body():
        async for event in service.stream_events(task_id=task_id, queue=queue):
            yield encode_agent_sse(event)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Agent-Task-ID": str(task_id),
        },
    )


@router.get("/tasks/{task_id}", summary="查询当前用户的 Agent 任务")
async def get_agent_task(
    task_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[AgentService, Depends(get_agent_service)],
) -> dict:
    task = await service.get_task(task_id, security.user_id, security.tenant_id)
    return success(AgentTaskView.model_validate(task).model_dump(mode="json"))


@router.get("/tasks", summary="分页查询当前用户的 Agent 任务")
async def list_agent_tasks(
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[AgentService, Depends(get_agent_service)],
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict:
    items, total = await service.list_tasks(
        security.user_id, security.tenant_id, limit=limit, offset=offset
    )
    page = AgentTaskPage(
        items=[AgentTaskView.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )
    return success(page.model_dump(mode="json"))


@router.get("/tasks/{task_id}/events", summary="分页查询 Agent 执行事件")
async def get_agent_events(
    task_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[AgentService, Depends(get_agent_service)],
    after_sequence: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict:
    effective_limit = min(limit, service.settings.agent_event_page_max_size)
    events = await service.list_events(
        task_id,
        security.user_id,
        security.tenant_id,
        after_sequence=after_sequence,
        limit=effective_limit,
    )
    items = [AgentEventView.model_validate(item) for item in events]
    page = AgentEventPage(
        items=items,
        after_sequence=after_sequence,
        limit=effective_limit,
        next_after_sequence=items[-1].sequence if items else after_sequence,
    )
    return success(page.model_dump(mode="json"))


@router.post("/tasks/{task_id}/cancel", summary="幂等请求取消 Agent 任务")
async def cancel_agent_task(
    task_id: UUID,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[AgentService, Depends(get_agent_service)],
) -> dict:
    task, signalled = await service.cancel(
        task_id=task_id,
        user_id=security.user_id,
        tenant_id=security.tenant_id,
        request_id=_request_id(request),
    )
    result = AgentCancelResult(
        task_id=task.id,
        status=task.status,
        cancel_requested=task.cancel_requested_at is not None,
        process_signalled=signalled,
    )
    return success(result.model_dump(mode="json"))
