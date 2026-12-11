"""基于 PostgreSQL Claim/Lease 的 Workflow Worker。"""

import asyncio
import logging
from collections.abc import Mapping
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from uuid import uuid4

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.workflow import WorkflowTask
from app.repositories.workflow_repository import WorkflowRepository
from app.workflow.core.context import WorkflowRuntimeContext
from app.workflow.core.enums import (
    WorkflowEventType,
    WorkflowExecutionStatus,
    WorkflowExecutionTrigger,
    WorkflowStatus,
)
from app.workflow.engine.engine import WorkflowEngine

logger = logging.getLogger(__name__)


class WorkflowWorker:
    """短事务 Claim，Graph 执行不占用数据库事务，心跳使用独立 Session。"""

    def __init__(
        self,
        *,
        engine: WorkflowEngine,
        session_factory: async_sessionmaker[AsyncSession],
        worker_id: str,
        services: Mapping[str, object] | None = None,
        poll_seconds: float = 1.0,
        lease_seconds: int = 60,
        heartbeat_seconds: int = 15,
        max_concurrency: int = 4,
    ) -> None:
        if heartbeat_seconds >= lease_seconds:
            raise ValueError("heartbeat must be shorter than lease")
        self.engine = engine
        self.session_factory = session_factory
        self.worker_id = worker_id.strip()
        if not self.worker_id:
            raise ValueError("worker_id cannot be blank")
        self.services = MappingProxyType(dict(services or {}))
        self.poll_seconds = poll_seconds
        self.lease_seconds = lease_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self._slots = asyncio.Semaphore(max_concurrency)
        self._running: set[asyncio.Task[None]] = set()
        self._stopping = asyncio.Event()

    async def run_once(self) -> bool:
        """认领并启动一个任务；返回是否领取成功。"""

        now = datetime.now(UTC)
        async with self.session_factory() as session:
            repository = WorkflowRepository(session)
            task = await repository.claim_next(
                worker_id=self.worker_id,
                now=now,
                lease_expires_at=now + timedelta(seconds=self.lease_seconds),
            )
            if task is None:
                await session.rollback()
                return False
            execution = await repository.create_execution(
                workflow_id=task.id,
                request_id=f"worker-{uuid4()}",
                trigger=(
                    WorkflowExecutionTrigger.RESUME
                    if getattr(task, "_claimed_from_status", "") == WorkflowStatus.RESUMING.value
                    else (
                        WorkflowExecutionTrigger.RECOVERY
                        if task.retry_count > 0
                        else WorkflowExecutionTrigger.START
                    )
                ),
                worker_id=self.worker_id,
            )
            await repository.update_execution(
                execution.id,
                status=WorkflowExecutionStatus.RUNNING,
                values={"started_at": now},
            )
            await repository.append_event(
                workflow_id=task.id,
                execution_id=execution.id,
                event_type=WorkflowEventType.WORKFLOW_STARTED,
                request_id=execution.request_id,
                tenant_id=task.tenant_id,
                summary="Workflow Worker 已开始执行",
                event_data={"worker_id": self.worker_id},
            )
            await session.commit()

        await self._slots.acquire()
        running = asyncio.create_task(self._execute(task, execution))
        self._running.add(running)
        running.add_done_callback(self._task_done)
        return True

    def _task_done(self, task: asyncio.Task[None]) -> None:
        self._running.discard(task)
        self._slots.release()
        if not task.cancelled() and task.exception() is not None:
            logger.error("workflow worker task failed: %s", task.exception())

    async def _heartbeat(self, workflow_id) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_seconds)
            now = datetime.now(UTC)
            async with self.session_factory() as session:
                renewed = await WorkflowRepository(session).renew_lease(
                    workflow_id=workflow_id,
                    worker_id=self.worker_id,
                    now=now,
                    lease_expires_at=now + timedelta(seconds=self.lease_seconds),
                )
                if not renewed:
                    await session.rollback()
                    raise RuntimeError("Workflow lease was lost")
                await session.commit()

    async def _execute(self, task, execution) -> None:
        heartbeat = asyncio.create_task(self._heartbeat(task.id))
        try:
            context = WorkflowRuntimeContext(
                user_id=task.user_id,
                workflow_id=task.id,
                execution_id=execution.id,
                request_id=execution.request_id,
                services=self.services,
            )
            initial_state = {
                "workflow_id": str(task.id),
                "execution_id": str(execution.id),
                "workflow_type": task.workflow_type,
                "workflow_version": task.workflow_version,
                "input_payload": task.input_payload,
            }
            if getattr(task, "_claimed_from_status", "") == WorkflowStatus.RESUMING.value:
                async with self.session_factory() as session:
                    approval = await WorkflowRepository(session).latest_decided_approval(
                        task.id, task.user_id
                    )
                if approval is None or approval.decision_payload is None:
                    raise RuntimeError("Workflow resume requires a decided approval")
                result = await self.engine.resume(
                    name=task.workflow_type,
                    version=task.workflow_version,
                    thread_id=task.thread_id,
                    decision=approval.decision_payload,
                    context=context,
                )
            else:
                result = await self.engine.invoke(
                    name=task.workflow_type,
                    version=task.workflow_version,
                    thread_id=task.thread_id,
                    state=initial_state,
                    context=context,
                )
            if "__interrupt__" in result:
                await self._mark_interrupted(task, execution, result["__interrupt__"])
                return
            # API 可能在 Graph 执行期间写入取消请求；完成落库前必须再次读取事实，
            # 防止成功结果把 cancelling 状态覆盖回 completed。
            async with self.session_factory() as session:
                current = await WorkflowRepository(session).get_task_for_user(
                    task.id, task.user_id
                )
            if current is not None and (
                current.cancel_requested_at is not None
                or current.status == WorkflowStatus.CANCELLING.value
            ):
                await self._mark_cancelled(task, execution)
                return
            now = datetime.now(UTC)
            async with self.session_factory() as session:
                repository = WorkflowRepository(session)
                await repository.update_execution(
                    execution.id,
                    status=WorkflowExecutionStatus.COMPLETED,
                    values={"finished_at": now},
                )
                await session.execute(
                    update(WorkflowTask)
                    .where(
                        WorkflowTask.id == task.id,
                        WorkflowTask.lease_owner == self.worker_id,
                    )
                    .values(
                        status=WorkflowStatus.COMPLETED.value,
                        result_payload=result,
                        completed_at=now,
                        lease_owner=None,
                        lease_expires_at=None,
                        row_version=WorkflowTask.row_version + 1,
                    )
                )
                await repository.append_event(
                    workflow_id=task.id,
                    execution_id=execution.id,
                    event_type=WorkflowEventType.WORKFLOW_COMPLETED,
                    request_id=execution.request_id,
                    summary="Workflow 执行完成",
                    event_data={"result": result.get("result", {})},
                )
                await session.commit()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._mark_failed(task, execution, exc)
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat

    async def _mark_interrupted(self, task, execution, interrupts) -> None:
        now = datetime.now(UTC)
        value = (
            interrupts[0].value
            if interrupts and hasattr(interrupts[0], "value")
            else {"reason": "approval_required"}
        )
        async with self.session_factory() as session:
            repository = WorkflowRepository(session)
            await repository.update_execution(
                execution.id,
                status=WorkflowExecutionStatus.INTERRUPTED,
                values={"finished_at": now},
            )
            await repository.create_approval(
                workflow_id=task.id,
                execution_id=execution.id,
                user_id=task.user_id,
                action_type=str(value.get("action", "workflow_approval")),
                request_payload=value,
            )
            await session.execute(
                update(WorkflowTask)
                .where(WorkflowTask.id == task.id, WorkflowTask.lease_owner == self.worker_id)
                .values(
                    status=WorkflowStatus.AWAITING_APPROVAL.value,
                    lease_owner=None,
                    lease_expires_at=None,
                    row_version=WorkflowTask.row_version + 1,
                )
            )
            await repository.append_event(
                workflow_id=task.id,
                execution_id=execution.id,
                event_type=WorkflowEventType.APPROVAL_REQUIRED,
                request_id=execution.request_id,
                summary="Workflow 等待人工审批",
                event_data=value,
            )
            await session.commit()

    async def _mark_failed(self, task, execution, exc: Exception) -> None:
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            repository = WorkflowRepository(session)
            await repository.update_execution(
                execution.id,
                status=WorkflowExecutionStatus.FAILED,
                values={
                    "finished_at": now,
                    "error_code": "WORKFLOW_EXECUTION_FAILED",
                    "error_message": str(exc)[:2000],
                    "error_type": type(exc).__name__,
                },
            )
            await session.execute(
                update(WorkflowTask)
                .where(WorkflowTask.id == task.id, WorkflowTask.lease_owner == self.worker_id)
                .values(
                    status=WorkflowStatus.FAILED.value,
                    error_code="WORKFLOW_EXECUTION_FAILED",
                    error_message=str(exc)[:2000],
                    error_type=type(exc).__name__,
                    completed_at=now,
                    lease_owner=None,
                    lease_expires_at=None,
                    row_version=WorkflowTask.row_version + 1,
                )
            )
            await repository.append_event(
                workflow_id=task.id,
                execution_id=execution.id,
                event_type=WorkflowEventType.WORKFLOW_FAILED,
                request_id=execution.request_id,
                summary="Workflow 执行失败",
                event_data={"code": "WORKFLOW_EXECUTION_FAILED", "type": type(exc).__name__},
            )
            await session.commit()

    async def _mark_cancelled(self, task, execution) -> None:
        """在节点边界把持久化取消请求收敛为终态。"""

        now = datetime.now(UTC)
        async with self.session_factory() as session:
            repository = WorkflowRepository(session)
            await repository.update_execution(
                execution.id,
                status=WorkflowExecutionStatus.CANCELLED,
                values={"finished_at": now},
            )
            await session.execute(
                update(WorkflowTask)
                .where(
                    WorkflowTask.id == task.id,
                    WorkflowTask.lease_owner == self.worker_id,
                )
                .values(
                    status=WorkflowStatus.CANCELLED.value,
                    completed_at=now,
                    lease_owner=None,
                    lease_expires_at=None,
                    row_version=WorkflowTask.row_version + 1,
                )
            )
            await repository.append_event(
                workflow_id=task.id,
                execution_id=execution.id,
                event_type=WorkflowEventType.WORKFLOW_CANCELLED,
                request_id=execution.request_id,
                summary="Workflow 已响应取消请求",
                event_data={},
            )
            await session.commit()

    async def serve(self) -> None:
        while not self._stopping.is_set():
            claimed = await self.run_once()
            if not claimed:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._stopping.wait(), timeout=self.poll_seconds)

    async def close(self) -> None:
        self._stopping.set()
        if self._running:
            await asyncio.gather(*tuple(self._running), return_exceptions=True)
