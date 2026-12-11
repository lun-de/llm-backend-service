"""Multi-Agent API 应用服务：用户隔离、幂等创建和 Workflow 协调。"""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.multi_agent.core import CollaborationPolicy, CollaborationStatus
from app.multi_agent.registry import AgentRegistry
from app.repositories.multi_agent_repository import MultiAgentRepository
from app.services.workflow_service import WorkflowService
from app.workflow.persistence import WorkflowPersistenceService
from app.security.context import SecurityContext


@dataclass(frozen=True, slots=True)
class MultiAgentCreateResult:
    collaboration: object
    created: bool


class MultiAgentService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        registry: AgentRegistry,
        workflow_service: WorkflowService,
        deployment_policy: CollaborationPolicy | None = None,
    ) -> None:
        self.session = session
        self.registry = registry
        self.workflow_service = workflow_service
        self.deployment_policy = deployment_policy or CollaborationPolicy()
        self.repository = MultiAgentRepository(session)

    @staticmethod
    def _request_hash(goal: str, input_payload: dict, policy: CollaborationPolicy) -> str:
        canonical = json.dumps(
            {
                "goal": goal,
                "input": input_payload,
                "policy": policy.model_dump(mode="json"),
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode()).hexdigest()

    async def create(
        self,
        *,
        user_id: str,
        request_id: str,
        goal: str,
        input_payload: dict,
        policy: CollaborationPolicy,
        idempotency_key: str | None,
        security_context: SecurityContext | None = None,
    ) -> MultiAgentCreateResult:
        self._enforce_deployment_limits(policy)
        digest = self._request_hash(goal, input_payload, policy)
        if idempotency_key:
            existing = await self.repository.find_collaboration_by_idempotency(
                user_id, idempotency_key,
                security_context.tenant_id if security_context else "dev-tenant",
            )
            if existing is not None:
                if existing.request_hash != digest:
                    raise AppError(
                        "MULTI_AGENT_IDEMPOTENCY_CONFLICT",
                        "Idempotency key was used with a different request",
                        status_code=409,
                    )
                return MultiAgentCreateResult(existing, False)
        collaboration_id = uuid4()
        snapshots = [
            {
                "agent_id": item.agent_id,
                "version": item.version,
                "role": item.role,
                "capabilities": sorted(item.capabilities),
                "input_schema": item.input_schema,
                "output_schema": item.output_schema,
                "allowed_tools": sorted(item.allowed_tools),
            }
            for item in self.registry.list()
        ]
        collaboration = await self.repository.create_collaboration(
            id=collaboration_id,
            tenant_id=security_context.tenant_id if security_context else "dev-tenant",
            user_id=user_id,
            security_snapshot=(
                {
                    "request_id": security_context.request_id,
                    "roles": sorted(security_context.roles),
                    "permissions": sorted(security_context.permissions),
                    "resource_scope": security_context.resource_scope.model_dump(mode="json"),
                    "policy_version": security_context.policy_version,
                }
                if security_context else {}
            ),
            status=CollaborationStatus.QUEUED.value,
            goal=goal,
            input_payload=input_payload,
            policy_snapshot=policy.model_dump(mode="json"),
            agent_snapshots=snapshots,
            client_idempotency_key=idempotency_key,
            request_hash=digest,
        )
        try:
            workflow = await WorkflowPersistenceService(self.session).create_task(
                user_id=user_id,
                tenant_id=security_context.tenant_id if security_context else "dev-tenant",
                workflow_type="multi_agent_reconciliation",
                workflow_version="1.0",
                input_payload={
                    "collaboration_id": str(collaboration_id),
                    "goal": goal,
                },
                config_snapshot=policy.model_dump(mode="json"),
                request_id=request_id,
                idempotency_key=f"multi-agent:{collaboration_id}",
            )
            await self.repository.update_collaboration(
                collaboration_id, workflow_id=workflow.task.id
            )
            await self.session.commit()
            await self.session.refresh(collaboration)
            await self.workflow_service.dispatcher.dispatch(workflow.task.id)
            return MultiAgentCreateResult(collaboration, True)
        except Exception:
            await self.session.rollback()
            raise

    def _enforce_deployment_limits(self, requested: CollaborationPolicy) -> None:
        """请求只能收紧资源额度，不能扩大部署级上限。"""

        numeric_fields = (
            "max_tasks",
            "max_parallel_agents",
            "max_depth",
            "max_rounds",
            "max_attempts_per_task",
            "max_execution_seconds",
            "max_llm_calls",
            "max_total_tokens",
        )
        exceeded = [
            name
            for name in numeric_fields
            if getattr(requested, name) > getattr(self.deployment_policy, name)
        ]
        deployment_cost = self.deployment_policy.max_estimated_cost
        if (
            deployment_cost is not None
            and (
                requested.max_estimated_cost is None
                or requested.max_estimated_cost > deployment_cost
            )
        ):
            exceeded.append("max_estimated_cost")
        if exceeded:
            raise AppError(
                "MULTI_AGENT_POLICY_EXCEEDS_LIMIT",
                "Requested policy exceeds deployment limits",
                status_code=422,
                details={"fields": exceeded},
            )

    async def get(
        self, collaboration_id: UUID, user_id: str, tenant_id: str = "dev-tenant"
    ):
        """按租户和用户双重边界读取，避免相同 user_id 跨租户发生 IDOR。"""
        item = await self.repository.get_collaboration_for_user(
            collaboration_id, user_id, tenant_id
        )
        if item is None:
            raise AppError(
                "MULTI_AGENT_TASK_NOT_FOUND", "Multi-agent task not found", status_code=404
            )
        return item

    async def tasks(self, collaboration_id: UUID, user_id: str, tenant_id: str = "dev-tenant"):
        await self.get(collaboration_id, user_id, tenant_id)
        return await self.repository.list_tasks(collaboration_id)

    async def executions(self, collaboration_id: UUID, user_id: str, tenant_id: str = "dev-tenant"):
        await self.get(collaboration_id, user_id, tenant_id)
        return await self.repository.list_executions(collaboration_id)

    async def messages(self, collaboration_id: UUID, user_id: str, tenant_id: str = "dev-tenant"):
        await self.get(collaboration_id, user_id, tenant_id)
        return await self.repository.list_messages(collaboration_id)

    async def agents(self, collaboration_id: UUID, user_id: str, tenant_id: str = "dev-tenant") -> list[dict]:
        item = await self.get(collaboration_id, user_id, tenant_id)
        tasks = await self.repository.list_tasks(collaboration_id)
        if not tasks:
            return item.agent_snapshots
        participants: dict[tuple[str, str], dict] = {}
        for task in tasks:
            if task.assigned_agent_id and task.assigned_agent_version:
                participants[(task.assigned_agent_id, task.assigned_agent_version)] = {
                    "agent_id": task.assigned_agent_id,
                    "version": task.assigned_agent_version,
                    "capability": task.capability,
                    "delegation_task_id": str(task.id),
                    "selection_reason": f"提供任务要求的 capability: {task.capability}",
                }
        return list(participants.values())

    async def conflicts(self, collaboration_id: UUID, user_id: str, tenant_id: str = "dev-tenant"):
        await self.get(collaboration_id, user_id, tenant_id)
        return await self.repository.list_conflicts(collaboration_id)

    async def cancel(self, collaboration_id: UUID, user_id: str, tenant_id: str = "dev-tenant"):
        item = await self.get(collaboration_id, user_id, tenant_id)
        if item.status in {"completed", "failed", "cancelled"}:
            return item
        target = (
            CollaborationStatus.CANCELLING
            if item.status == CollaborationStatus.RUNNING.value
            else CollaborationStatus.CANCELLED
        )
        await self.repository.update_collaboration(
            collaboration_id,
            status=target.value,
            cancel_requested_at=datetime.now(UTC),
            row_version=item.row_version + 1,
        )
        if item.workflow_id is not None:
            await self.workflow_service.cancel(item.workflow_id, user_id, tenant_id)
        await self.session.commit()
        return await self.get(collaboration_id, user_id, tenant_id)

    async def resume(self, collaboration_id: UUID, user_id: str, tenant_id: str = "dev-tenant"):
        item = await self.get(collaboration_id, user_id, tenant_id)
        if item.workflow_id is None:
            raise AppError(
                "MULTI_AGENT_NOT_RESUMABLE", "Workflow link is missing", status_code=409
            )
        await self.workflow_service.resume(item.workflow_id, user_id, tenant_id)
        await self.repository.update_collaboration(
            collaboration_id,
            status=CollaborationStatus.RUNNING.value,
            row_version=item.row_version + 1,
        )
        await self.session.commit()
        return await self.get(collaboration_id, user_id, tenant_id)
