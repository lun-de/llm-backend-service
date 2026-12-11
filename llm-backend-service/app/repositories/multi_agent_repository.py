"""Multi-Agent 业务事实 Repository；事务由上层 Service 管理。"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.multi_agent import (
    MultiAgentCollaboration,
    MultiAgentConflict,
    MultiAgentExecution,
    MultiAgentMessage,
    MultiAgentTask,
    MultiAgentTaskDependency,
)
from app.multi_agent.core import AgentMessageContract


class MultiAgentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_collaboration(self, **values: object) -> MultiAgentCollaboration:
        item = MultiAgentCollaboration(**values)
        self.session.add(item)
        await self.session.flush()
        return item

    async def get_collaboration_for_user(
        self, collaboration_id: UUID, user_id: str, tenant_id: str = "dev-tenant"
    ) -> MultiAgentCollaboration | None:
        result = await self.session.execute(
            select(MultiAgentCollaboration).where(
                MultiAgentCollaboration.id == collaboration_id,
                MultiAgentCollaboration.user_id == user_id,
                MultiAgentCollaboration.tenant_id == tenant_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_collaboration(self, collaboration_id: UUID) -> MultiAgentCollaboration | None:
        return await self.session.get(MultiAgentCollaboration, collaboration_id)

    async def find_collaboration_by_idempotency(
        self, user_id: str, key: str, tenant_id: str = "dev-tenant"
    ) -> MultiAgentCollaboration | None:
        result = await self.session.execute(
            select(MultiAgentCollaboration).where(
                MultiAgentCollaboration.user_id == user_id,
                MultiAgentCollaboration.tenant_id == tenant_id,
                MultiAgentCollaboration.client_idempotency_key == key,
            )
        )
        return result.scalar_one_or_none()

    async def create_task(self, **values: object) -> MultiAgentTask:
        item = MultiAgentTask(**values)
        self.session.add(item)
        await self.session.flush()
        return item

    async def get_task(self, task_id: UUID) -> MultiAgentTask | None:
        return await self.session.get(MultiAgentTask, task_id)

    async def list_tasks(self, collaboration_id: UUID) -> list[MultiAgentTask]:
        result = await self.session.execute(
            select(MultiAgentTask)
            .where(MultiAgentTask.collaboration_id == collaboration_id)
            .order_by(MultiAgentTask.priority, MultiAgentTask.created_at, MultiAgentTask.id)
        )
        return list(result.scalars())

    async def find_task_by_idempotency(
        self, collaboration_id: UUID, key: str
    ) -> MultiAgentTask | None:
        result = await self.session.execute(
            select(MultiAgentTask).where(
                MultiAgentTask.collaboration_id == collaboration_id,
                MultiAgentTask.idempotency_key == key,
            )
        )
        return result.scalar_one_or_none()

    async def add_dependency(self, task_id: UUID, depends_on_task_id: UUID) -> None:
        self.session.add(
            MultiAgentTaskDependency(
                task_id=task_id, depends_on_task_id=depends_on_task_id
            )
        )
        await self.session.flush()

    async def dependency_ids(self, task_id: UUID) -> list[UUID]:
        result = await self.session.execute(
            select(MultiAgentTaskDependency.depends_on_task_id).where(
                MultiAgentTaskDependency.task_id == task_id
            )
        )
        return list(result.scalars())

    async def create_execution(self, **values: object) -> MultiAgentExecution:
        task_id = values["task_id"]
        result = await self.session.execute(
            select(func.max(MultiAgentExecution.attempt)).where(
                MultiAgentExecution.task_id == task_id
            )
        )
        item = MultiAgentExecution(attempt=(result.scalar_one_or_none() or 0) + 1, **values)
        self.session.add(item)
        await self.session.flush()
        return item

    async def list_executions(self, collaboration_id: UUID) -> list[MultiAgentExecution]:
        result = await self.session.execute(
            select(MultiAgentExecution)
            .join(MultiAgentTask, MultiAgentTask.id == MultiAgentExecution.task_id)
            .where(MultiAgentTask.collaboration_id == collaboration_id)
            .order_by(MultiAgentExecution.created_at, MultiAgentExecution.id)
        )
        return list(result.scalars())

    async def list_task_executions(self, task_id: UUID) -> list[MultiAgentExecution]:
        result = await self.session.execute(
            select(MultiAgentExecution)
            .where(MultiAgentExecution.task_id == task_id)
            .order_by(MultiAgentExecution.attempt)
        )
        return list(result.scalars())

    async def append_message(self, message: AgentMessageContract) -> MultiAgentMessage:
        sequence_result = await self.session.execute(
            update(MultiAgentCollaboration)
            .where(MultiAgentCollaboration.id == message.collaboration_id)
            .values(last_message_sequence=MultiAgentCollaboration.last_message_sequence + 1)
            .returning(MultiAgentCollaboration.last_message_sequence)
        )
        sequence = sequence_result.scalar_one_or_none()
        if sequence is None:
            raise LookupError("multi-agent collaboration does not exist")
        item = MultiAgentMessage(
            id=message.message_id,
            collaboration_id=message.collaboration_id,
            task_id=message.task_id,
            sequence=sequence,
            source_agent=message.source_agent,
            target_agent=message.target_agent,
            message_type=message.message_type.value,
            payload_schema=message.payload_schema,
            payload=message.payload,
            correlation_id=message.correlation_id,
            causation_id=message.causation_id,
        )
        self.session.add(item)
        await self.session.flush()
        return item

    async def list_messages(self, collaboration_id: UUID) -> list[MultiAgentMessage]:
        result = await self.session.execute(
            select(MultiAgentMessage)
            .where(MultiAgentMessage.collaboration_id == collaboration_id)
            .order_by(MultiAgentMessage.sequence)
        )
        return list(result.scalars())

    async def create_conflict(self, **values: object) -> MultiAgentConflict:
        item = MultiAgentConflict(**values)
        self.session.add(item)
        await self.session.flush()
        return item

    async def list_conflicts(self, collaboration_id: UUID) -> list[MultiAgentConflict]:
        result = await self.session.execute(
            select(MultiAgentConflict)
            .where(MultiAgentConflict.collaboration_id == collaboration_id)
            .order_by(MultiAgentConflict.created_at)
        )
        return list(result.scalars())

    async def update_collaboration(
        self, collaboration_id: UUID, **values: object
    ) -> None:
        await self.session.execute(
            update(MultiAgentCollaboration)
            .where(MultiAgentCollaboration.id == collaboration_id)
            .values(updated_at=func.now(), **values)
        )

    async def increment_usage(
        self,
        collaboration_id: UUID,
        *,
        executions: int = 0,
        llm_calls: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
    ) -> None:
        """使用 SQL 原子加法，避免并行 Agent 丢失 Usage 更新。"""

        await self.session.execute(
            update(MultiAgentCollaboration)
            .where(MultiAgentCollaboration.id == collaboration_id)
            .values(
                execution_count=MultiAgentCollaboration.execution_count + executions,
                llm_call_count=MultiAgentCollaboration.llm_call_count + llm_calls,
                input_tokens=MultiAgentCollaboration.input_tokens + input_tokens,
                output_tokens=MultiAgentCollaboration.output_tokens + output_tokens,
                total_tokens=MultiAgentCollaboration.total_tokens + total_tokens,
                updated_at=func.now(),
            )
        )

    async def update_task(self, task_id: UUID, **values: object) -> None:
        await self.session.execute(
            update(MultiAgentTask).where(MultiAgentTask.id == task_id).values(**values)
        )

    async def update_execution(self, execution_id: UUID, **values: object) -> None:
        await self.session.execute(
            update(MultiAgentExecution)
            .where(MultiAgentExecution.id == execution_id)
            .values(**values)
        )
