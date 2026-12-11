"""Multi-Agent 任务、执行、消息、结果和 SSE API。"""

import asyncio
import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.response import success
from app.security.context import SecurityContext
from app.security.dependencies import get_authorized_security_context as get_security_context
from app.db.session import SessionFactory, get_db_session
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.multi_agent import (
    MultiAgentCollaborationView,
    MultiAgentCreateRequest,
    MultiAgentExecutionView,
    MultiAgentMessageView,
    MultiAgentTaskView,
)
from app.schemas.workflow import WorkflowEventView
from app.services.multi_agent_service import MultiAgentService
from app.services.workflow_service import WorkflowService
from app.multi_agent.core import CollaborationPolicy
from app.workflow.worker.dispatcher import PostgresDispatcher

router = APIRouter(prefix="/multi-agent/tasks", tags=["multi-agent"])


def get_multi_agent_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MultiAgentService:
    workflow_service = WorkflowService(
        session=session,
        registry=request.app.state.workflow_runtime.registry,
        dispatcher=PostgresDispatcher(),
    )
    return MultiAgentService(
        session=session,
        registry=request.app.state.multi_agent_registry,
        workflow_service=workflow_service,
        deployment_policy=CollaborationPolicy(
            max_tasks=request.app.state.settings.multi_agent_max_tasks,
            max_parallel_agents=request.app.state.settings.multi_agent_max_parallel_agents,
            max_depth=request.app.state.settings.multi_agent_max_depth,
            max_rounds=request.app.state.settings.multi_agent_max_rounds,
            max_attempts_per_task=request.app.state.settings.multi_agent_max_attempts_per_task,
            max_execution_seconds=request.app.state.settings.multi_agent_max_execution_seconds,
            max_llm_calls=request.app.state.settings.multi_agent_max_llm_calls,
            max_total_tokens=request.app.state.settings.multi_agent_max_total_tokens,
            max_estimated_cost=request.app.state.settings.multi_agent_max_estimated_cost,
        ),
    )


@router.post("")
async def create_task(
    payload: MultiAgentCreateRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MultiAgentService, Depends(get_multi_agent_service)],
) -> dict:
    created = await service.create(
        user_id=security.user_id,
        security_context=security,
        request_id=str(request.state.request_id),
        goal=payload.goal,
        input_payload=payload.input,
        policy=payload.policy,
        idempotency_key=payload.idempotency_key,
    )
    return success(
        {
            "created": created.created,
            "task": MultiAgentCollaborationView.model_validate(
                created.collaboration
            ).model_dump(mode="json"),
        }
    )


@router.get("/{task_id}")
async def get_task(
    task_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MultiAgentService, Depends(get_multi_agent_service)],
) -> dict:
    return success(
        MultiAgentCollaborationView.model_validate(
            await service.get(task_id, security.user_id, security.tenant_id)
        ).model_dump(mode="json")
    )


@router.get("/{task_id}/agents")
async def get_agents(task_id: UUID, security: Annotated[SecurityContext, Depends(get_security_context)], service: Annotated[MultiAgentService, Depends(get_multi_agent_service)]) -> dict:
    return success(await service.agents(task_id, security.user_id, security.tenant_id))


@router.get("/{task_id}/subtasks")
async def get_subtasks(task_id: UUID, security: Annotated[SecurityContext, Depends(get_security_context)], service: Annotated[MultiAgentService, Depends(get_multi_agent_service)]) -> dict:
    items = await service.tasks(task_id, security.user_id, security.tenant_id)
    result = []
    for item in items:
        view = MultiAgentTaskView.model_validate(item).model_dump(mode="json")
        view["dependency_ids"] = [
            str(value) for value in await service.repository.dependency_ids(item.id)
        ]
        result.append(view)
    return success(result)


@router.get("/{task_id}/executions")
async def get_executions(task_id: UUID, security: Annotated[SecurityContext, Depends(get_security_context)], service: Annotated[MultiAgentService, Depends(get_multi_agent_service)]) -> dict:
    items = await service.executions(task_id, security.user_id, security.tenant_id)
    return success([MultiAgentExecutionView.model_validate(item).model_dump(mode="json") for item in items])


@router.get("/{task_id}/messages")
async def get_messages(task_id: UUID, security: Annotated[SecurityContext, Depends(get_security_context)], service: Annotated[MultiAgentService, Depends(get_multi_agent_service)]) -> dict:
    items = await service.messages(task_id, security.user_id, security.tenant_id)
    return success([MultiAgentMessageView.model_validate(item).model_dump(mode="json") for item in items])


@router.get("/{task_id}/conflicts")
async def get_conflicts(task_id: UUID, security: Annotated[SecurityContext, Depends(get_security_context)], service: Annotated[MultiAgentService, Depends(get_multi_agent_service)]) -> dict:
    items = await service.conflicts(task_id, security.user_id, security.tenant_id)
    return success([
        {
            "id": str(item.id),
            "conflict_type": item.conflict_type,
            "field_path": item.field_path,
            "candidate_payloads": item.candidate_payloads,
            "status": item.status,
            "resolution_payload": item.resolution_payload,
            "resolution_rule": item.resolution_rule,
            "reviewed_by": item.reviewed_by,
        }
        for item in items
    ])


@router.get("/{task_id}/result")
async def get_result(task_id: UUID, security: Annotated[SecurityContext, Depends(get_security_context)], service: Annotated[MultiAgentService, Depends(get_multi_agent_service)]) -> dict:
    item = await service.get(task_id, security.user_id, security.tenant_id)
    return success({"task_id": str(item.id), "status": item.status, "result": item.result_payload, "error": {"code": item.error_code, "message": item.error_message} if item.error_code else None})


@router.post("/{task_id}/cancel")
async def cancel_task(task_id: UUID, security: Annotated[SecurityContext, Depends(get_security_context)], service: Annotated[MultiAgentService, Depends(get_multi_agent_service)]) -> dict:
    return success(MultiAgentCollaborationView.model_validate(await service.cancel(task_id, security.user_id, security.tenant_id)).model_dump(mode="json"))


@router.post("/{task_id}/resume")
async def resume_task(task_id: UUID, security: Annotated[SecurityContext, Depends(get_security_context)], service: Annotated[MultiAgentService, Depends(get_multi_agent_service)]) -> dict:
    return success(MultiAgentCollaborationView.model_validate(await service.resume(task_id, security.user_id, security.tenant_id)).model_dump(mode="json"))


@router.get("/{task_id}/stream")
async def stream_task(
    task_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MultiAgentService, Depends(get_multi_agent_service)],
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    collaboration = await service.get(task_id, security.user_id, security.tenant_id)
    if collaboration.workflow_id is None:
        raise RuntimeError("multi-agent task has no workflow")
    workflow_id = collaboration.workflow_id
    cursor = int(last_event_id or 0)

    async def body():
        nonlocal cursor
        idle = 0
        while True:
            async with SessionFactory() as session:
                repository = WorkflowRepository(session)
                events = await repository.list_events_for_user(
                    workflow_id=workflow_id,
                    user_id=security.user_id,
                    tenant_id=security.tenant_id,
                    after_sequence=cursor,
                    limit=200,
                )
                current = await repository.get_task_for_user(
                    workflow_id, security.user_id, security.tenant_id
                )
            for event in events:
                cursor = event.sequence
                payload = WorkflowEventView.model_validate(event).model_dump(mode="json")
                yield f"id: {cursor}\nevent: {event.event_type}\ndata: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n"
            if current is None or (
                current.status in {"completed", "failed", "cancelled"}
                and cursor >= current.last_event_sequence
            ):
                return
            idle += 1
            if idle % 15 == 0:
                yield ": heartbeat\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
