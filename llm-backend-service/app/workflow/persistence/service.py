"""Workflow 业务状态、创建幂等和事件事务边界。"""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workflow import WorkflowEvent, WorkflowTask
from app.repositories.workflow_repository import WorkflowRepository
from app.workflow.core.enums import (
    TERMINAL_WORKFLOW_STATUSES,
    WorkflowEventType,
    WorkflowStatus,
)
from app.workflow.core.lifecycle import require_workflow_transition


class WorkflowIdempotencyConflict(ValueError):
    pass


class StaleWorkflowVersionError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class WorkflowCreateResult:
    task: WorkflowTask
    created: bool


class WorkflowPersistenceService:
    """保证 Task 状态和公开 Event 在明确事务中写入。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = WorkflowRepository(session)

    @staticmethod
    def request_hash(
        *, workflow_type: str, input_payload: dict[str, Any], config_snapshot: dict[str, Any]
    ) -> str:
        canonical = json.dumps(
            {
                "workflow_type": workflow_type,
                "input": input_payload,
                "config": config_snapshot,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    async def create_task(
        self,
        *,
        user_id: str,
        workflow_type: str,
        workflow_version: str,
        input_payload: dict[str, Any],
        config_snapshot: dict[str, Any],
        request_id: str,
        idempotency_key: str | None,
        tenant_id: str = "dev-tenant",
    ) -> WorkflowCreateResult:
        normalized_user = user_id.strip()
        normalized_key = idempotency_key.strip() if idempotency_key else None
        if not normalized_user:
            raise ValueError("user_id cannot be blank")
        if idempotency_key is not None and not normalized_key:
            raise ValueError("idempotency_key cannot be blank")
        digest = self.request_hash(
            workflow_type=workflow_type,
            input_payload=input_payload,
            config_snapshot=config_snapshot,
        )
        try:
            if normalized_key:
                existing = await self.repository.find_by_idempotency(
                    normalized_user, normalized_key
                )
                if existing is not None:
                    if existing.request_hash != digest:
                        raise WorkflowIdempotencyConflict(
                            "idempotency key was already used with a different request"
                        )
                    return WorkflowCreateResult(existing, False)

            workflow_id = uuid4()
            task = await self.repository.create_task(
                id=workflow_id,
                tenant_id=tenant_id,
                user_id=normalized_user,
                workflow_type=workflow_type,
                workflow_version=workflow_version,
                thread_id=str(workflow_id),
                status=WorkflowStatus.QUEUED.value,
                input_payload=input_payload,
                config_snapshot=config_snapshot,
                client_idempotency_key=normalized_key,
                request_hash=digest,
                next_run_at=datetime.now(UTC),
            )
            await self.repository.append_event(
                workflow_id=task.id,
                event_type=WorkflowEventType.WORKFLOW_QUEUED,
                request_id=request_id,
                summary="Workflow 已进入执行队列",
                event_data={"workflow_type": workflow_type, "version": workflow_version},
            )
            await self.session.commit()
            # append_event 会用 SQL UPDATE 修改同一 Task 的 updated_at；显式刷新避免
            # API 序列化时触发异步 ORM 的隐式 IO（MissingGreenlet）。
            await self.session.refresh(task)
            return WorkflowCreateResult(task, True)
        except Exception:
            await self.session.rollback()
            raise

    async def transition(
        self,
        *,
        workflow_id: UUID,
        user_id: str,
        expected_version: int,
        target: WorkflowStatus,
        values: dict[str, object] | None = None,
    ) -> WorkflowTask | None:
        task = await self.repository.get_task_for_user(workflow_id, user_id)
        if task is None:
            return None
        current, destination = require_workflow_transition(task.status, target)
        if current == destination:
            return task
        changes = dict(values or {})
        now = datetime.now(UTC)
        if destination == WorkflowStatus.RUNNING and task.started_at is None:
            changes["started_at"] = now
        if destination in TERMINAL_WORKFLOW_STATUSES:
            changes["completed_at"] = now
            changes["lease_owner"] = None
            changes["lease_expires_at"] = None
        updated = await self.repository.transition_task(
            workflow_id=workflow_id,
            user_id=user_id,
            expected_version=expected_version,
            current_status=current,
            target_status=destination,
            values=changes,
        )
        if updated is None:
            await self.session.rollback()
            raise StaleWorkflowVersionError("workflow task version is stale")
        await self.session.commit()
        return updated

    async def append_event(
        self,
        *,
        workflow_id: UUID,
        event_type: WorkflowEventType,
        request_id: str,
        summary: str,
        event_data: dict[str, Any] | None = None,
        execution_id: UUID | None = None,
        node_name: str | None = None,
        node_execution_id: UUID | None = None,
    ) -> WorkflowEvent:
        try:
            event = await self.repository.append_event(
                workflow_id=workflow_id,
                event_type=event_type,
                request_id=request_id,
                summary=summary,
                event_data=event_data or {},
                execution_id=execution_id,
                node_name=node_name,
                node_execution_id=node_execution_id,
            )
            await self.session.commit()
            return event
        except Exception:
            await self.session.rollback()
            raise
