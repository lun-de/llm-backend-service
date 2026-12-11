"""Workflow 业务任务、执行、节点和事件 Repository。"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workflow import (
    WorkflowApproval,
    WorkflowEvent,
    WorkflowExecution,
    WorkflowNodeExecution,
    WorkflowTask,
)
from app.workflow.core.enums import (
    WorkflowApprovalStatus,
    WorkflowEventType,
    WorkflowExecutionStatus,
    WorkflowExecutionTrigger,
    WorkflowNodeStatus,
    WorkflowStatus,
)


class WorkflowRepository:
    """只执行数据库操作；事务由 WorkflowPersistenceService 管理。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_task(self, **values: object) -> WorkflowTask:
        task = WorkflowTask(**values)
        self.session.add(task)
        await self.session.flush()
        return task

    async def get_task_for_user(
        self, workflow_id: UUID, user_id: str, tenant_id: str = "dev-tenant"
    ) -> WorkflowTask | None:
        result = await self.session.execute(
            select(WorkflowTask).where(
                WorkflowTask.id == workflow_id,
                WorkflowTask.user_id == user_id,
                WorkflowTask.tenant_id == tenant_id,
            )
        )
        return result.scalar_one_or_none()

    async def find_by_idempotency(
        self, user_id: str, key: str
    ) -> WorkflowTask | None:
        result = await self.session.execute(
            select(WorkflowTask).where(
                WorkflowTask.user_id == user_id,
                WorkflowTask.client_idempotency_key == key,
            )
        )
        return result.scalar_one_or_none()

    async def list_tasks_for_user(
        self, user_id: str, *, limit: int, offset: int
    ) -> list[WorkflowTask]:
        result = await self.session.execute(
            select(WorkflowTask)
            .where(WorkflowTask.user_id == user_id)
            .order_by(WorkflowTask.updated_at.desc(), WorkflowTask.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars())

    async def list_executions_for_user(
        self, workflow_id: UUID, user_id: str
    ) -> list[WorkflowExecution]:
        result = await self.session.execute(
            select(WorkflowExecution)
            .join(WorkflowTask, WorkflowTask.id == WorkflowExecution.workflow_id)
            .where(
                WorkflowExecution.workflow_id == workflow_id,
                WorkflowTask.user_id == user_id,
            )
            .order_by(WorkflowExecution.attempt_number)
        )
        return list(result.scalars())

    async def claim_next(
        self,
        *,
        worker_id: str,
        now: datetime,
        lease_expires_at: datetime,
    ) -> WorkflowTask | None:
        """原子认领一个可运行任务。

        PostgreSQL 使用 ``FOR UPDATE SKIP LOCKED``，因此多个 Worker 不会领取同一
        行；SQLite 仅用于单进程测试，不承诺生产并发语义。
        """

        claimable = (
            WorkflowStatus.QUEUED.value,
            WorkflowStatus.RETRY_SCHEDULED.value,
            WorkflowStatus.RESUMING.value,
        )
        statement = (
            select(WorkflowTask)
            .where(
                WorkflowTask.status.in_(claimable),
                or_(WorkflowTask.next_run_at.is_(None), WorkflowTask.next_run_at <= now),
                or_(
                    WorkflowTask.lease_expires_at.is_(None),
                    WorkflowTask.lease_expires_at < now,
                ),
            )
            .order_by(WorkflowTask.next_run_at, WorkflowTask.created_at, WorkflowTask.id)
            .limit(1)
        )
        if self.session.bind is not None and self.session.bind.dialect.name == "postgresql":
            statement = statement.with_for_update(skip_locked=True)
        task = (await self.session.execute(statement)).scalar_one_or_none()
        if task is None:
            return None
        # 非持久化标记供 Worker 区分 start/retry/resume；不能写入 Checkpoint State。
        task._claimed_from_status = task.status
        task.lease_owner = worker_id
        task.lease_expires_at = lease_expires_at
        task.last_heartbeat_at = now
        task.status = WorkflowStatus.RUNNING.value
        task.started_at = task.started_at or now
        task.row_version += 1
        await self.session.flush()
        return task

    async def renew_lease(
        self,
        *,
        workflow_id: UUID,
        worker_id: str,
        now: datetime,
        lease_expires_at: datetime,
    ) -> bool:
        result = await self.session.execute(
            update(WorkflowTask)
            .where(
                WorkflowTask.id == workflow_id,
                WorkflowTask.lease_owner == worker_id,
                WorkflowTask.status == WorkflowStatus.RUNNING.value,
            )
            .values(last_heartbeat_at=now, lease_expires_at=lease_expires_at)
            .returning(WorkflowTask.id)
        )
        return result.scalar_one_or_none() is not None

    async def release_lease(self, *, workflow_id: UUID, worker_id: str) -> bool:
        result = await self.session.execute(
            update(WorkflowTask)
            .where(
                WorkflowTask.id == workflow_id,
                WorkflowTask.lease_owner == worker_id,
            )
            .values(lease_owner=None, lease_expires_at=None)
            .returning(WorkflowTask.id)
        )
        return result.scalar_one_or_none() is not None

    async def list_expired_running(
        self, *, now: datetime, limit: int = 100
    ) -> list[WorkflowTask]:
        result = await self.session.execute(
            select(WorkflowTask)
            .where(
                WorkflowTask.status == WorkflowStatus.RUNNING.value,
                WorkflowTask.lease_expires_at < now,
            )
            .order_by(WorkflowTask.lease_expires_at)
            .limit(limit)
        )
        return list(result.scalars())

    async def transition_task(
        self,
        *,
        workflow_id: UUID,
        user_id: str,
        expected_version: int,
        current_status: WorkflowStatus,
        target_status: WorkflowStatus,
        values: dict[str, object] | None = None,
    ) -> WorkflowTask | None:
        changes: dict[str, object] = {
            "status": target_status.value,
            "row_version": expected_version + 1,
            "updated_at": func.now(),
            **(values or {}),
        }
        result = await self.session.execute(
            update(WorkflowTask)
            .where(
                WorkflowTask.id == workflow_id,
                WorkflowTask.user_id == user_id,
                WorkflowTask.row_version == expected_version,
                WorkflowTask.status == current_status.value,
            )
            .values(**changes)
            .returning(WorkflowTask.id)
        )
        if result.scalar_one_or_none() is None:
            return None
        await self.session.flush()
        return await self.get_task_for_user(workflow_id, user_id)

    async def create_execution(
        self,
        *,
        workflow_id: UUID,
        request_id: str,
        trigger: WorkflowExecutionTrigger,
        parent_execution_id: UUID | None = None,
        worker_id: str | None = None,
    ) -> WorkflowExecution:
        result = await self.session.execute(
            select(func.max(WorkflowExecution.attempt_number)).where(
                WorkflowExecution.workflow_id == workflow_id
            )
        )
        attempt = (result.scalar_one_or_none() or 0) + 1
        execution = WorkflowExecution(
            workflow_id=workflow_id,
            parent_execution_id=parent_execution_id,
            attempt_number=attempt,
            trigger_type=trigger.value,
            status=WorkflowExecutionStatus.PENDING.value,
            request_id=request_id,
            worker_id=worker_id,
        )
        self.session.add(execution)
        await self.session.flush()
        return execution

    async def update_execution(
        self,
        execution_id: UUID,
        *,
        status: WorkflowExecutionStatus,
        values: dict[str, object] | None = None,
    ) -> None:
        await self.session.execute(
            update(WorkflowExecution)
            .where(WorkflowExecution.id == execution_id)
            .values(status=status.value, **(values or {}))
        )

    async def create_node_execution(
        self,
        *,
        workflow_id: UUID,
        execution_id: UUID,
        node_name: str,
        attempt_number: int,
        input_hash: str,
        branch_key: str | None = None,
        idempotency_key: str | None = None,
    ) -> WorkflowNodeExecution:
        record = WorkflowNodeExecution(
            workflow_id=workflow_id,
            execution_id=execution_id,
            node_name=node_name,
            branch_key=branch_key,
            attempt_number=attempt_number,
            status=WorkflowNodeStatus.RUNNING.value,
            input_hash=input_hash,
            idempotency_key=idempotency_key,
        )
        self.session.add(record)
        await self.session.flush()
        return record

    async def get_node_by_idempotency(
        self, idempotency_key: str
    ) -> WorkflowNodeExecution | None:
        result = await self.session.execute(
            select(WorkflowNodeExecution).where(
                WorkflowNodeExecution.idempotency_key == idempotency_key
            )
        )
        return result.scalar_one_or_none()

    async def append_event(
        self,
        *,
        workflow_id: UUID,
        event_type: WorkflowEventType,
        request_id: str,
        summary: str,
        event_data: dict,
        execution_id: UUID | None = None,
        node_name: str | None = None,
        node_execution_id: UUID | None = None,
        parent_execution_id: UUID | None = None,
    ) -> WorkflowEvent:
        sequence_result = await self.session.execute(
            update(WorkflowTask)
            .where(WorkflowTask.id == workflow_id)
            .values(
                last_event_sequence=WorkflowTask.last_event_sequence + 1,
                updated_at=func.now(),
            )
            .returning(WorkflowTask.last_event_sequence)
        )
        sequence = sequence_result.scalar_one_or_none()
        if sequence is None:
            raise LookupError("workflow task does not exist")
        event = WorkflowEvent(
            workflow_id=workflow_id,
            execution_id=execution_id,
            sequence=sequence,
            event_type=event_type.value,
            node_name=node_name,
            node_execution_id=node_execution_id,
            parent_execution_id=parent_execution_id,
            request_id=request_id,
            summary=summary,
            event_data=event_data,
        )
        self.session.add(event)
        await self.session.flush()
        return event

    async def list_events_for_user(
        self,
        *,
        workflow_id: UUID,
        user_id: str,
        after_sequence: int,
        limit: int,
        tenant_id: str = "dev-tenant",
    ) -> list[WorkflowEvent]:
        result = await self.session.execute(
            select(WorkflowEvent)
            .join(WorkflowTask, WorkflowTask.id == WorkflowEvent.workflow_id)
            .where(
                WorkflowEvent.workflow_id == workflow_id,
                WorkflowTask.user_id == user_id,
                WorkflowTask.tenant_id == tenant_id,
                WorkflowEvent.sequence > after_sequence,
            )
            .order_by(WorkflowEvent.sequence)
            .limit(limit)
        )
        return list(result.scalars())

    async def create_approval(
        self,
        *,
        workflow_id: UUID,
        execution_id: UUID | None,
        user_id: str,
        action_type: str,
        request_payload: dict,
        **security_values: object,
    ) -> WorkflowApproval:
        approval = WorkflowApproval(
            workflow_id=workflow_id,
            execution_id=execution_id,
            user_id=user_id,
            action_type=action_type,
            status=WorkflowApprovalStatus.PENDING.value,
            request_payload=request_payload,
            **security_values,
        )
        self.session.add(approval)
        await self.session.flush()
        return approval

    async def get_approval_for_user(
        self, approval_id: UUID, user_id: str
    ) -> WorkflowApproval | None:
        result = await self.session.execute(
            select(WorkflowApproval).where(
                WorkflowApproval.id == approval_id,
                WorkflowApproval.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_approval(self, approval_id: UUID) -> WorkflowApproval | None:
        return await self.session.get(WorkflowApproval, approval_id)

    async def list_approvals_for_user(
        self, workflow_id: UUID, user_id: str
    ) -> list[WorkflowApproval]:
        result = await self.session.execute(
            select(WorkflowApproval)
            .where(
                WorkflowApproval.workflow_id == workflow_id,
                WorkflowApproval.user_id == user_id,
            )
            .order_by(WorkflowApproval.created_at, WorkflowApproval.id)
        )
        return list(result.scalars())

    async def latest_decided_approval(
        self, workflow_id: UUID, user_id: str
    ) -> WorkflowApproval | None:
        result = await self.session.execute(
            select(WorkflowApproval)
            .where(
                WorkflowApproval.workflow_id == workflow_id,
                WorkflowApproval.user_id == user_id,
                WorkflowApproval.status.in_(("approved", "rejected")),
            )
            .order_by(WorkflowApproval.decided_at.desc(), WorkflowApproval.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def decide_approval(
        self,
        *,
        approval_id: UUID,
        user_id: str,
        expected_version: int,
        status: WorkflowApprovalStatus,
        decision_payload: dict,
        comment: str | None,
        decided_at: datetime,
        decided_by: str | None = None,
    ) -> WorkflowApproval | None:
        result = await self.session.execute(
            update(WorkflowApproval)
            .where(
                WorkflowApproval.id == approval_id,
                WorkflowApproval.user_id == user_id,
                WorkflowApproval.status == WorkflowApprovalStatus.PENDING.value,
                WorkflowApproval.row_version == expected_version,
            )
            .values(
                status=status.value,
                decision_payload=decision_payload,
                decision_comment=comment,
                decided_by=decided_by or user_id,
                decided_at=decided_at,
                row_version=expected_version + 1,
            )
            .returning(WorkflowApproval.id)
        )
        if result.scalar_one_or_none() is None:
            return None
        await self.session.flush()
        return await self.get_approval_for_user(approval_id, user_id)
