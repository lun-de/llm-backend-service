"""Workflow Controller 与可重连 SSE 事件流。"""

import asyncio
import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.response import success
from app.core.security import get_current_user_id
from app.security.context import SecurityContext
from app.security.dependencies import get_authorized_security_context as get_security_context
from app.security.context import SecurityContext
from app.security.dependencies import get_security_context
from app.db.session import SessionFactory, get_db_session
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.workflow import (
    ApprovalDecisionRequest,
    WorkflowApprovalView,
    WorkflowCreateRequest,
    WorkflowEventView,
    WorkflowExecutionView,
    WorkflowTaskView,
)
from app.services.workflow_service import WorkflowService
from app.workflow.approval import ApprovalDecision, WorkflowApprovalService
from app.workflow.worker.dispatcher import PostgresDispatcher

router = APIRouter(prefix="/workflows", tags=["workflows"])
approval_router = APIRouter(prefix="/workflow-approvals", tags=["workflows"])


def get_workflow_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> WorkflowService:
    return WorkflowService(
        session=session,
        registry=request.app.state.workflow_runtime.registry,
        dispatcher=PostgresDispatcher(),
    )


def _request_id(request: Request) -> str:
    return str(request.state.request_id)


def _event_frame(event) -> str:
    payload = WorkflowEventView.model_validate(event).model_dump(mode="json")
    return (
        f"id: {event.sequence}\n"
        f"event: {event.event_type}\n"
        f"data: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n"
    )


@router.post("", summary="创建异步 Workflow")
async def create_workflow(
    payload: WorkflowCreateRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[WorkflowService, Depends(get_workflow_service)],
) -> dict:
    created = await service.create(
        user_id=security.user_id,
        tenant_id=security.tenant_id,
        request_id=_request_id(request),
        workflow_type=payload.workflow_type,
        version=payload.version,
        input_payload=payload.input,
        config=payload.config,
        idempotency_key=payload.idempotency_key,
    )
    return success({
        "created": created.created,
        "task": WorkflowTaskView.model_validate(created.task).model_dump(mode="json"),
    })


@router.get("/{workflow_id}", summary="查询 Workflow 状态")
async def get_workflow(workflow_id: UUID, user_id: Annotated[str, Depends(get_current_user_id)], service: Annotated[WorkflowService, Depends(get_workflow_service)]) -> dict:
    return success(WorkflowTaskView.model_validate(await service.get(workflow_id, user_id)).model_dump(mode="json"))


@router.get("/{workflow_id}/result", summary="查询 Workflow 结果")
async def get_workflow_result(workflow_id: UUID, user_id: Annotated[str, Depends(get_current_user_id)], service: Annotated[WorkflowService, Depends(get_workflow_service)]) -> dict:
    task = await service.get(workflow_id, user_id)
    return success({"workflow_id": str(task.id), "status": task.status, "result": task.result_payload, "error": {"code": task.error_code, "message": task.error_message} if task.error_code else None})


@router.get("/{workflow_id}/executions", summary="查询执行历史")
async def get_executions(workflow_id: UUID, user_id: Annotated[str, Depends(get_current_user_id)], service: Annotated[WorkflowService, Depends(get_workflow_service)]) -> dict:
    await service.get(workflow_id, user_id)
    items = await service.repository.list_executions_for_user(workflow_id, user_id)
    return success([WorkflowExecutionView.model_validate(item).model_dump(mode="json") for item in items])


@router.get("/{workflow_id}/events", summary="游标查询 Workflow 事件")
async def get_events(workflow_id: UUID, user_id: Annotated[str, Depends(get_current_user_id)], service: Annotated[WorkflowService, Depends(get_workflow_service)], after_sequence: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=1000)) -> dict:
    await service.get(workflow_id, user_id)
    items = await service.repository.list_events_for_user(workflow_id=workflow_id, user_id=user_id, after_sequence=after_sequence, limit=limit)
    return success([WorkflowEventView.model_validate(item).model_dump(mode="json") for item in items])


@router.get("/{workflow_id}/events/stream", summary="可重连 Workflow SSE")
async def stream_events(
    workflow_id: UUID,
    user_id: Annotated[str, Depends(get_current_user_id)],
    service: Annotated[WorkflowService, Depends(get_workflow_service)],
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    task = await service.get(workflow_id, user_id)
    cursor = int(last_event_id or 0)

    async def body():
        nonlocal cursor
        idle = 0
        while True:
            async with SessionFactory() as session:
                repository = WorkflowRepository(session)
                events = await repository.list_events_for_user(workflow_id=workflow_id, user_id=user_id, after_sequence=cursor, limit=200)
                current = await repository.get_task_for_user(workflow_id, user_id)
            for event in events:
                cursor = event.sequence
                yield _event_frame(event)
            if current is None or (current.status in {"completed", "failed", "cancelled"} and cursor >= current.last_event_sequence):
                return
            idle += 1
            if idle % 15 == 0:
                yield ": heartbeat\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "X-Workflow-ID": str(task.id)})


@router.post("/{workflow_id}/pause")
async def pause_workflow(workflow_id: UUID, request: Request, user_id: Annotated[str, Depends(get_current_user_id)], service: Annotated[WorkflowService, Depends(get_workflow_service)]) -> dict:
    return success(WorkflowTaskView.model_validate(await service.pause(workflow_id, user_id, _request_id(request))).model_dump(mode="json"))


@router.post("/{workflow_id}/resume")
async def resume_workflow(workflow_id: UUID, user_id: Annotated[str, Depends(get_current_user_id)], service: Annotated[WorkflowService, Depends(get_workflow_service)]) -> dict:
    return success(WorkflowTaskView.model_validate(await service.resume(workflow_id, user_id)).model_dump(mode="json"))


@router.post("/{workflow_id}/cancel")
async def cancel_workflow(workflow_id: UUID, user_id: Annotated[str, Depends(get_current_user_id)], service: Annotated[WorkflowService, Depends(get_workflow_service)]) -> dict:
    return success(WorkflowTaskView.model_validate(await service.cancel(workflow_id, user_id)).model_dump(mode="json"))


@router.get("/{workflow_id}/approvals")
async def list_approvals(workflow_id: UUID, user_id: Annotated[str, Depends(get_current_user_id)], service: Annotated[WorkflowService, Depends(get_workflow_service)]) -> dict:
    await service.get(workflow_id, user_id)
    items = await service.repository.list_approvals_for_user(workflow_id, user_id)
    return success([WorkflowApprovalView.model_validate(item).model_dump(mode="json") for item in items])


@approval_router.get("/{approval_id}")
async def get_approval(approval_id: UUID, user_id: Annotated[str, Depends(get_current_user_id)], session: Annotated[AsyncSession, Depends(get_db_session)]) -> dict:
    item = await WorkflowRepository(session).get_approval_for_user(approval_id, user_id)
    if item is None:
        from app.core.exceptions import AppError
        raise AppError("WORKFLOW_APPROVAL_NOT_FOUND", "Approval not found", status_code=404)
    return success(WorkflowApprovalView.model_validate(item).model_dump(mode="json"))


@approval_router.post("/{approval_id}/decision")
async def decide_approval(approval_id: UUID, payload: ApprovalDecisionRequest, request: Request, security: Annotated[SecurityContext, Depends(get_security_context)], session: Annotated[AsyncSession, Depends(get_db_session)]) -> dict:
    item = await WorkflowApprovalService(session).decide(
        approval_id=approval_id,
        user_id=security.user_id,
        expected_version=payload.expected_version,
        decision=ApprovalDecision(payload.decision),
        parameters=payload.parameters,
        comment=payload.comment,
        approver_permissions=security.permissions,
        tenant_id=security.tenant_id,
    )
    await WorkflowService(
        session=session,
        registry=request.app.state.workflow_runtime.registry,
        dispatcher=PostgresDispatcher(),
    ).resume(item.workflow_id, item.user_id, item.tenant_id)
    return success(WorkflowApprovalView.model_validate(item).model_dump(mode="json"))
