"""Agent State 持久化事务服务。"""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.core import AgentState, AgentStateMachine, AgentStatus
from app.agent.persistence.exceptions import (
    AgentPersistenceError,
    UnsafeAgentResumeError,
)
from app.models.agent_task import AgentExecutionEvent, AgentTask
from app.repositories.agent_state_repository import AgentStateRepository


class AgentStatePersistenceService:
    """提供保存、所有权隔离查询、取消和安全恢复门禁。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = AgentStateRepository(session)

    async def persist(
        self, state: AgentState, tenant_id: str = "dev-tenant"
    ) -> AgentTask:
        """任务摘要、State 快照与新增事件在同一事务中提交。"""

        try:
            task = await self.repository.save(state, tenant_id)
            await self.session.commit()
            return task
        except Exception:
            await self.session.rollback()
            raise

    async def get_state(self, task_id: UUID, user_id: str, tenant_id: str = "dev-tenant") -> AgentState | None:
        return await self.repository.get_state_for_user(task_id, user_id, tenant_id)

    async def get_task(self, task_id: UUID, user_id: str, tenant_id: str = "dev-tenant") -> AgentTask | None:
        return await self.repository.get_for_user(task_id, user_id, tenant_id)

    async def list_tasks(
        self, user_id: str, tenant_id: str = "dev-tenant", *, limit: int = 50, offset: int = 0
    ) -> tuple[list[AgentTask], int]:
        items = await self.repository.list_for_user(
            user_id, tenant_id=tenant_id, limit=limit, offset=offset
        )
        total = await self.repository.count_for_user(user_id, tenant_id)
        return items, total

    async def list_events(
        self,
        task_id: UUID,
        user_id: str,
        tenant_id: str = "dev-tenant",
        *,
        after_sequence: int = 0,
        limit: int = 1_000,
    ) -> list[AgentExecutionEvent]:
        return await self.repository.list_events_for_user(
            task_id,
            user_id,
            tenant_id,
            after_sequence=after_sequence,
            limit=limit,
        )

    async def cancel(
        self, task_id: UUID, user_id: str, *, request_id: str,
        tenant_id: str = "dev-tenant",
    ) -> AgentState | None:
        state = await self.repository.get_state_for_user(task_id, user_id, tenant_id)
        if state is None:
            return None
        if state.execution_status not in {AgentStatus.PENDING, AgentStatus.RUNNING}:
            raise AgentPersistenceError("terminal agent task cannot be cancelled")
        cancelled = AgentStateMachine.cancel(state, request_id=request_id)
        await self.persist(cancelled, tenant_id)
        return cancelled

    async def load_for_resume(
        self, task_id: UUID, user_id: str, tenant_id: str = "dev-tenant"
    ) -> AgentState | None:
        """默认拒绝恢复，直到任务具备可验证的幂等和副作用恢复证明。"""

        task = await self.repository.get_for_user(task_id, user_id, tenant_id)
        if task is None:
            return None
        if not task.resume_allowed:
            raise UnsafeAgentResumeError(
                "agent task cannot resume without persisted idempotency guarantees"
            )
        # 当前版本不会写入 resume_allowed=True；保留分支作为未来安全扩展点。
        return await self.repository.get_state_for_user(task_id, user_id, tenant_id)
