"""Agent State Repository：任务归属、快照更新和事件幂等追加。"""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.core import AgentEvent, AgentState, AgentStatus
from app.agent.persistence.codec import AgentStateCodec
from app.agent.persistence.exceptions import StaleAgentStateError
from app.models.agent_task import AgentExecutionEvent, AgentTask


class AgentStateRepository:
    """只执行数据库操作；commit/rollback 由 PersistenceService 统一负责。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def save(
        self, state: AgentState, tenant_id: str = "dev-tenant"
    ) -> AgentTask:
        """保存完整快照，并只追加数据库尚未存在的事件。"""

        payload = AgentStateCodec.encode_state(state)
        task = await self.session.get(AgentTask, state.task_id)
        if task is None:
            task = AgentTask(
                id=state.task_id, user_id=state.user_id, tenant_id=tenant_id
            )
            self.session.add(task)
        else:
            if task.user_id != state.user_id:
                raise StaleAgentStateError("agent task ownership cannot change")
            if task.tenant_id != tenant_id:
                raise StaleAgentStateError("agent task tenant cannot change")
            persisted_updated_at = self._payload_updated_at(task.state_payload)
            if persisted_updated_at > state.updated_at:
                raise StaleAgentStateError("cannot overwrite a newer agent state")
            if task.status in {
                AgentStatus.COMPLETED.value,
                AgentStatus.FAILED.value,
                AgentStatus.CANCELLED.value,
            } and task.state_payload != payload:
                raise StaleAgentStateError("terminal agent state is immutable")

        self._apply_state(task, state, payload)
        await self._append_events(state)
        await self.session.flush()
        return task

    async def get_for_user(
        self, task_id: UUID, user_id: str, tenant_id: str = "dev-tenant"
    ) -> AgentTask | None:
        result = await self.session.execute(
            select(AgentTask).where(
                AgentTask.id == task_id,
                AgentTask.user_id == user_id,
                AgentTask.tenant_id == tenant_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_state_for_user(
        self, task_id: UUID, user_id: str, tenant_id: str = "dev-tenant"
    ) -> AgentState | None:
        task = await self.get_for_user(task_id, user_id, tenant_id)
        if task is None:
            return None
        events = await self.list_events_for_user(task_id, user_id, tenant_id)
        payload = dict(task.state_payload)
        payload["execution_events"] = [
            self._event_payload(event) for event in events
        ]
        return AgentState.model_validate(payload)

    async def list_events_for_user(
        self,
        task_id: UUID,
        user_id: str,
        tenant_id: str = "dev-tenant",
        *,
        after_sequence: int = 0,
        limit: int = 1_000,
    ) -> list[AgentExecutionEvent]:
        """通过 join task 执行所有权隔离，避免只凭 task_id 泄露事件。"""

        result = await self.session.execute(
            select(AgentExecutionEvent)
            .join(AgentTask, AgentTask.id == AgentExecutionEvent.task_id)
            .where(
                AgentExecutionEvent.task_id == task_id,
                AgentTask.user_id == user_id,
                AgentTask.tenant_id == tenant_id,
                AgentExecutionEvent.sequence > after_sequence,
            )
            .order_by(AgentExecutionEvent.sequence)
            .limit(limit)
        )
        return list(result.scalars())

    async def list_for_user(
        self, user_id: str, *, limit: int, offset: int,
        tenant_id: str = "dev-tenant",
    ) -> list[AgentTask]:
        result = await self.session.execute(
            select(AgentTask)
            .where(
                AgentTask.user_id == user_id,
                AgentTask.tenant_id == tenant_id,
            )
            .order_by(AgentTask.updated_at.desc(), AgentTask.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars())

    async def count_for_user(
        self, user_id: str, tenant_id: str = "dev-tenant"
    ) -> int:
        result = await self.session.execute(
            select(func.count(AgentTask.id)).where(
                AgentTask.user_id == user_id,
                AgentTask.tenant_id == tenant_id,
            )
        )
        return int(result.scalar_one())

    async def mark_cancel_requested(
        self, task_id: UUID, user_id: str, tenant_id: str = "dev-tenant"
    ) -> bool:
        """幂等记录取消意图，不提前把尚未清理的执行伪装成 cancelled。"""

        result = await self.session.execute(
            update(AgentTask)
            .where(
                AgentTask.id == task_id,
                AgentTask.user_id == user_id,
                AgentTask.tenant_id == tenant_id,
                AgentTask.status.in_(("pending", "running")),
            )
            .values(cancel_requested_at=func.coalesce(AgentTask.cancel_requested_at, func.now()))
        )
        return bool(result.rowcount)

    async def _append_events(self, state: AgentState) -> None:
        result = await self.session.execute(
            select(AgentExecutionEvent)
            .where(AgentExecutionEvent.task_id == state.task_id)
            .order_by(AgentExecutionEvent.sequence)
        )
        existing = list(result.scalars())
        if len(existing) > len(state.execution_events):
            raise StaleAgentStateError("agent state is missing persisted events")
        for stored, event in zip(existing, state.execution_events, strict=False):
            if stored.id != event.event_id or stored.sequence != event.sequence:
                raise StaleAgentStateError("persisted agent event history cannot be rewritten")
        for event in state.execution_events[len(existing) :]:
            self.session.add(self._event_model(state.task_id, event))

    @staticmethod
    def _apply_state(
        task: AgentTask, state: AgentState, payload: dict
    ) -> None:
        task.conversation_id = state.conversation_id
        task.goal = state.original_input
        task.status = state.execution_status.value
        task.current_step = state.current_step
        task.tool_call_count = state.tool_call_count
        task.final_answer = state.final_answer
        task.error_code = state.error.code if state.error else None
        task.error_message = state.error.message if state.error else None
        task.error_retryable = state.error.retryable if state.error else False
        task.input_tokens = state.aggregate_usage.input_tokens
        task.output_tokens = state.aggregate_usage.output_tokens
        task.total_tokens = state.aggregate_usage.total_tokens
        task.resume_allowed = False
        task.state_payload = payload
        task.created_at = state.created_at
        task.updated_at = state.updated_at

    @staticmethod
    def _event_model(task_id: UUID, event: AgentEvent) -> AgentExecutionEvent:
        return AgentExecutionEvent(
            id=event.event_id,
            task_id=task_id,
            request_id=event.request_id,
            event_type=event.type.value,
            sequence=event.sequence,
            step_number=event.step_number,
            tool_call_id=event.tool_call_id,
            tool_name=event.tool_name,
            summary=event.summary,
            event_data=AgentStateCodec.encode_event_data(event),
            created_at=event.created_at,
        )

    @staticmethod
    def _event_payload(event: AgentExecutionEvent) -> dict:
        created_at = event.created_at
        if created_at.tzinfo is None:
            # SQLite 测试会丢失 timezone 标记；数据库值按 UTC 写入。
            created_at = created_at.replace(tzinfo=UTC)
        return {
            "event_id": event.id,
            "task_id": event.task_id,
            "request_id": event.request_id,
            "type": event.event_type,
            "sequence": event.sequence,
            "step_number": event.step_number,
            "summary": event.summary,
            "tool_call_id": event.tool_call_id,
            "tool_name": event.tool_name,
            "data": event.event_data,
            "created_at": created_at,
        }

    @staticmethod
    def _payload_updated_at(payload: dict) -> datetime:
        value = payload.get("updated_at")
        if isinstance(value, datetime):
            return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        parsed = datetime.fromisoformat(str(value))
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
