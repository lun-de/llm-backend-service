"""Workflow API 业务服务：隔离、生命周期控制与查询。"""

from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.repositories.workflow_repository import WorkflowRepository
from app.workflow.core.enums import WorkflowEventType, WorkflowStatus
from app.workflow.engine.registry import GraphRegistry, WorkflowNotRegisteredError
from app.workflow.persistence import WorkflowPersistenceService


class WorkflowDispatcher(Protocol):
    async def dispatch(self, workflow_id: UUID) -> None: ...


class WorkflowService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        registry: GraphRegistry,
        dispatcher: WorkflowDispatcher,
    ) -> None:
        self.session = session
        self.repository = WorkflowRepository(session)
        self.persistence = WorkflowPersistenceService(session)
        self.registry = registry
        self.dispatcher = dispatcher

    async def create(
        self,
        *,
        user_id: str,
        request_id: str,
        workflow_type: str,
        version: str | None,
        input_payload: dict[str, Any],
        config: dict[str, Any],
        idempotency_key: str | None,
        tenant_id: str = "dev-tenant",
    ):
        try:
            definition = self.registry.resolve(workflow_type, version)
        except WorkflowNotRegisteredError as exc:
            raise AppError("WORKFLOW_NOT_REGISTERED", str(exc), status_code=422) from exc
        created = await self.persistence.create_task(
            user_id=user_id,
            tenant_id=tenant_id,
            workflow_type=definition.name,
            workflow_version=definition.version,
            input_payload=input_payload,
            config_snapshot=config,
            request_id=request_id,
            idempotency_key=idempotency_key,
        )
        if created.created:
            await self.dispatcher.dispatch(created.task.id)
        return created

    async def get(
        self, workflow_id: UUID, user_id: str, tenant_id: str = "dev-tenant"
    ):
        task = await self.repository.get_task_for_user(
            workflow_id, user_id, tenant_id
        )
        if task is None:
            raise AppError("WORKFLOW_NOT_FOUND", "Workflow not found", status_code=404)
        return task

    async def pause(self, workflow_id: UUID, user_id: str, request_id: str, tenant_id: str = "dev-tenant"):
        task = await self.get(workflow_id, user_id, tenant_id)
        if task.status != WorkflowStatus.RUNNING.value:
            raise AppError("WORKFLOW_NOT_RUNNING", "Workflow is not running", status_code=409)
        return await self.persistence.transition(
            workflow_id=workflow_id,
            user_id=user_id,
            expected_version=task.row_version,
            target=WorkflowStatus.PAUSED,
            values={"pause_requested_at": datetime.now(UTC)},
        )

    async def resume(self, workflow_id: UUID, user_id: str, tenant_id: str = "dev-tenant"):
        task = await self.get(workflow_id, user_id, tenant_id)
        if task.status not in {
            WorkflowStatus.PAUSED.value,
            WorkflowStatus.AWAITING_APPROVAL.value,
            WorkflowStatus.MANUAL_REVIEW.value,
        }:
            raise AppError("WORKFLOW_NOT_RESUMABLE", "Workflow cannot be resumed", status_code=409)
        resumed = await self.persistence.transition(
            workflow_id=workflow_id,
            user_id=user_id,
            expected_version=task.row_version,
            target=WorkflowStatus.RESUMING,
            values={"next_run_at": datetime.now(UTC)},
        )
        await self.dispatcher.dispatch(workflow_id)
        return resumed

    async def cancel(self, workflow_id: UUID, user_id: str, tenant_id: str = "dev-tenant"):
        task = await self.get(workflow_id, user_id, tenant_id)
        if task.status in {"completed", "failed", "cancelled"}:
            return task
        # 尚未执行和等待态可直接取消；运行态先进入 cancelling，由 Worker 收敛。
        target = (
            WorkflowStatus.CANCELLING
            if task.status == WorkflowStatus.RUNNING.value
            else WorkflowStatus.CANCELLED
        )
        return await self.persistence.transition(
            workflow_id=workflow_id,
            user_id=user_id,
            expected_version=task.row_version,
            target=target,
            values={"cancel_requested_at": datetime.now(UTC)},
        )
