"""Supervisor-Worker 协作应用服务，连接持久化、Registry 与 AgentRuntime。"""

import hashlib
import asyncio
import json
import logging
from datetime import UTC, datetime
from time import perf_counter
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.multi_agent.aggregation import ResultAggregator, ResultReviewer
from app.multi_agent.communication import AgentMessageRouter
from app.multi_agent.context import AgentContextBuilder
from app.multi_agent.core import (
    AgentExecutionStatus,
    AgentMessageType,
    AgentPermissionContext,
    CollaborationPolicy,
    CollaborationStatus,
    ConflictStatus,
    DelegationTaskStatus,
)
from app.multi_agent.delegation import AgentSelector, MultiAgentPlanner
from app.multi_agent.execution import ExecutionGuard, MultiAgentRuntimeAdapter
from app.multi_agent.registry import AgentRegistry
from app.repositories.multi_agent_repository import MultiAgentRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.workflow.core.enums import WorkflowEventType

logger = logging.getLogger(__name__)


class MultiAgentOrchestrator:
    """供 LangGraph Node 调用的传输无关编排服务。

    每个方法自行创建短生命周期 AsyncSession，因此 LangGraph `Send` 的并行分支不会
    共享请求级 Session。
    """

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        registry: AgentRegistry,
        runtime_adapter: MultiAgentRuntimeAdapter,
    ) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.runtime_adapter = runtime_adapter
        self.planner = MultiAgentPlanner()
        self.selector = AgentSelector(registry)
        self.guard = ExecutionGuard()
        self.aggregator = ResultAggregator()
        self.reviewer = ResultReviewer()
        self._collaboration_slots: dict[UUID, asyncio.Semaphore] = {}

    async def ensure_plan(
        self, collaboration_id: UUID, *, request_id: str = "multi-agent-plan"
    ) -> list[str]:
        async with self.session_factory() as session:
            repository = MultiAgentRepository(session)
            collaboration = await repository.get_collaboration(collaboration_id)
            if collaboration is None:
                raise LookupError("multi-agent collaboration does not exist")
            existing = await repository.list_tasks(collaboration_id)
            if existing:
                return [str(item.id) for item in existing]
            policy = CollaborationPolicy.model_validate(collaboration.policy_snapshot)
            plan = self.planner.plan(
                goal=collaboration.goal, input_payload=collaboration.input_payload
            )
            self.guard.check(
                collaboration, policy, task_count=len(plan.tasks), depth=0
            )
            created = {}
            for spec in plan.tasks:
                definition = self.selector.select(
                    spec.capability,
                    permission_context=AgentPermissionContext(
                        user_id=collaboration.user_id,
                        tenant_id=collaboration.tenant_id,
                        roles=frozenset(
                            collaboration.security_snapshot.get("roles", [])
                        ),
                        permissions=frozenset(
                            collaboration.security_snapshot.get("permissions", [])
                        ),
                    ),
                )
                input_payload = {
                    "objective": spec.objective,
                    "input_data": spec.input,
                    "dependency_result_refs": spec.dependencies,
                }
                # 在持久化之前使用 Agent Definition 指定的 Schema 校验输入。
                validated = self.registry.schemas.validate(
                    definition.input_schema, input_payload
                ).model_dump(mode="json")
                digest = hashlib.sha256(
                    json.dumps(validated, ensure_ascii=False, sort_keys=True).encode()
                ).hexdigest()
                task = await repository.create_task(
                    collaboration_id=collaboration_id,
                    task_key=spec.task_key,
                    title=spec.title,
                    objective=spec.objective,
                    capability=spec.capability,
                    status=DelegationTaskStatus.ASSIGNED.value,
                    assigned_agent_id=definition.agent_id,
                    assigned_agent_version=definition.version,
                    input_schema=definition.input_schema,
                    output_schema=definition.output_schema,
                    input_payload=validated,
                    idempotency_key=digest,
                    input_hash=digest,
                    depth=0,
                    round_no=collaboration.current_round,
                    priority=spec.priority,
                    timeout_seconds=definition.max_execution_time,
                )
                created[spec.task_key] = task
            for spec in plan.tasks:
                task = created[spec.task_key]
                if spec.parent_task_key:
                    task.parent_task_id = created[spec.parent_task_key].id
                for dependency_key in spec.dependencies:
                    await repository.add_dependency(task.id, created[dependency_key].id)
            await repository.update_collaboration(
                collaboration_id,
                status=CollaborationStatus.RUNNING.value,
                started_at=collaboration.started_at or datetime.now(UTC),
                current_round=collaboration.current_round + 1,
                row_version=collaboration.row_version + 1,
            )
            if collaboration.workflow_id is not None:
                await WorkflowRepository(session).append_event(
                    workflow_id=collaboration.workflow_id,
                    event_type=WorkflowEventType.MULTI_AGENT_PLAN_CREATED,
                    request_id=request_id,
                    summary="Multi-Agent 结构化任务计划已创建",
                    event_data={
                        "collaboration_id": str(collaboration_id),
                        "task_count": len(created),
                        "capabilities": sorted({item.capability for item in plan.tasks}),
                    },
                )
            await session.commit()
            logger.info(
                "multi_agent_plan_created",
                extra={
                    "fields": {
                        "collaboration_id": str(collaboration_id),
                        "task_count": len(created),
                    }
                },
            )
            return [str(item.id) for item in created.values()]

    async def execute_task(self, task_id: UUID, *, request_id: str) -> dict:
        """幂等执行一个已分配任务，并把 Usage 聚合回 Collaboration。"""

        async with self.session_factory() as session:
            repository = MultiAgentRepository(session)
            task = await repository.get_task(task_id)
            if task is None:
                raise LookupError("delegation task does not exist")
            collaboration = await repository.get_collaboration(task.collaboration_id)
            if collaboration is None:
                raise LookupError("collaboration does not exist")
            if task.status == DelegationTaskStatus.COMPLETED.value:
                return {
                    "task_id": str(task.id),
                    "status": task.status,
                    "output_ref": str(task.id),
                }
            if collaboration.cancel_requested_at is not None:
                await repository.update_task(
                    task.id,
                    status=DelegationTaskStatus.CANCELLED.value,
                    finished_at=datetime.now(UTC),
                )
                await session.commit()
                return {"task_id": str(task.id), "status": "cancelled", "output_ref": None}
            definition = self.registry.get(
                task.assigned_agent_id or "", task.assigned_agent_version
            )
            policy = CollaborationPolicy.model_validate(collaboration.policy_snapshot)
            attempts = await repository.list_task_executions(task.id)
            if len(attempts) >= policy.max_attempts_per_task:
                return {
                    "task_id": str(task.id),
                    "status": task.status,
                    "output_ref": None,
                    "retryable": False,
                }
            fingerprint = self.guard.fingerprint(
                goal=collaboration.goal,
                capability=task.capability,
                payload=task.input_payload,
            )
            self.guard.check(
                collaboration,
                policy,
                task_count=len(await repository.list_tasks(collaboration.id)),
                depth=task.depth,
                fingerprint=fingerprint,
            )
            execution = await repository.create_execution(
                task_id=task.id,
                agent_id=definition.agent_id,
                agent_version=definition.version,
                status=AgentExecutionStatus.RUNNING.value,
                request_id=request_id,
                model=definition.model,
                prompt_version=definition.prompt_version,
                started_at=datetime.now(UTC),
            )
            context = await AgentContextBuilder(repository).build(
                collaboration=collaboration, task=task, definition=definition
            )
            await repository.update_task(
                task.id,
                status=DelegationTaskStatus.RUNNING.value,
                started_at=task.started_at or datetime.now(UTC),
            )
            await repository.increment_usage(collaboration.id, executions=1)
            await AgentMessageRouter(repository, self.registry.schemas).send(
                collaboration_id=collaboration.id,
                task_id=task.id,
                source_agent="supervisor",
                target_agent=definition.agent_id,
                message_type=AgentMessageType.TASK_ASSIGNED,
                payload_schema=definition.input_schema,
                payload=task.input_payload,
                correlation_id=str(task.id),
            )
            if collaboration.workflow_id is not None:
                await WorkflowRepository(session).append_event(
                    workflow_id=collaboration.workflow_id,
                    event_type=WorkflowEventType.MULTI_AGENT_TASK_STARTED,
                    request_id=request_id,
                    summary=f"Agent {definition.agent_id} 开始执行子任务",
                    event_data={
                        "collaboration_id": str(collaboration.id),
                        "delegation_task_id": str(task.id),
                        "agent_id": definition.agent_id,
                        "agent_version": definition.version,
                    },
                )
            await session.commit()

        logger.info(
            "multi_agent_task_started",
            extra={
                "fields": {
                    "collaboration_id": str(collaboration.id),
                    "delegation_task_id": str(task.id),
                    "agent_id": definition.agent_id,
                    "agent_execution_id": str(execution.id),
                }
            },
        )

        started = perf_counter()
        try:
            slots = self._collaboration_slots.setdefault(
                collaboration.id, asyncio.Semaphore(policy.max_parallel_agents)
            )
            async with slots:
                outcome = await asyncio.wait_for(
                    self.runtime_adapter.execute(
                        definition=definition, context=context, request_id=request_id
                    ),
                    timeout=task.timeout_seconds,
                )
            output = self.registry.schemas.validate(
                definition.output_schema, outcome.result.model_dump(mode="json")
            ).model_dump(mode="json")
        except Exception as exc:
            now = datetime.now(UTC)
            timed_out = isinstance(exc, TimeoutError)
            execution_status = (
                AgentExecutionStatus.TIMEOUT if timed_out else AgentExecutionStatus.FAILED
            )
            task_status = (
                DelegationTaskStatus.TIMEOUT if timed_out else DelegationTaskStatus.FAILED
            )
            error_code = "AGENT_EXECUTION_TIMEOUT" if timed_out else "AGENT_EXECUTION_FAILED"
            async with self.session_factory() as session:
                repository = MultiAgentRepository(session)
                await repository.update_execution(
                    execution.id,
                    status=execution_status.value,
                    error_code=error_code,
                    error_message=str(exc)[:2000],
                    finished_at=now,
                    duration_ms=int((perf_counter() - started) * 1000),
                )
                await repository.update_task(
                    task_id,
                    status=task_status.value,
                    error_code=error_code,
                    error_message=str(exc)[:2000],
                    finished_at=now,
                )
                await AgentMessageRouter(repository, self.registry.schemas).send(
                    collaboration_id=collaboration.id,
                    task_id=task_id,
                    source_agent=definition.agent_id,
                    target_agent="supervisor",
                    message_type=AgentMessageType.TASK_FAILED,
                    payload_schema="multi_agent.error.v1",
                    payload={"code": error_code, "message": str(exc)[:2000], "retryable": execution.attempt < policy.max_attempts_per_task},
                    correlation_id=str(task_id),
                )
                if collaboration.workflow_id is not None:
                    await WorkflowRepository(session).append_event(
                        workflow_id=collaboration.workflow_id,
                        event_type=WorkflowEventType.MULTI_AGENT_TASK_FAILED,
                        request_id=request_id,
                        summary=f"Agent {definition.agent_id} 子任务执行失败",
                        event_data={
                            "collaboration_id": str(collaboration.id),
                            "delegation_task_id": str(task_id),
                            "agent_id": definition.agent_id,
                            "error_code": error_code,
                        },
                    )
                await session.commit()
            logger.warning(
                "multi_agent_task_failed",
                extra={
                    "fields": {
                        "collaboration_id": str(collaboration.id),
                        "delegation_task_id": str(task_id),
                        "agent_id": definition.agent_id,
                        "agent_execution_id": str(execution.id),
                        "error_code": error_code,
                    }
                },
            )
            return {
                "task_id": str(task_id),
                "status": task_status.value,
                "output_ref": None,
                "retryable": execution.attempt < policy.max_attempts_per_task,
            }

        usage = outcome.usage
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            repository = MultiAgentRepository(session)
            await repository.update_execution(
                execution.id,
                status=AgentExecutionStatus.COMPLETED.value,
                llm_calls=outcome.llm_calls,
                tool_calls=outcome.tool_call_count,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                total_tokens=usage.total_tokens,
                result_summary=outcome.result.summary[:2000],
                finished_at=now,
                duration_ms=int((perf_counter() - started) * 1000),
            )
            await repository.update_task(
                task_id,
                status=DelegationTaskStatus.COMPLETED.value,
                output_payload=output,
                finished_at=now,
            )
            await repository.increment_usage(
                collaboration.id,
                llm_calls=outcome.llm_calls,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                total_tokens=usage.total_tokens,
            )
            await AgentMessageRouter(repository, self.registry.schemas).send(
                collaboration_id=collaboration.id,
                task_id=task_id,
                source_agent=definition.agent_id,
                target_agent="supervisor",
                message_type=AgentMessageType.TASK_RESULT,
                payload_schema=definition.output_schema,
                payload=output,
                correlation_id=str(task_id),
            )
            if collaboration.workflow_id is not None:
                await WorkflowRepository(session).append_event(
                    workflow_id=collaboration.workflow_id,
                    event_type=WorkflowEventType.MULTI_AGENT_TASK_COMPLETED,
                    request_id=request_id,
                    summary=f"Agent {definition.agent_id} 子任务执行完成",
                    event_data={
                        "collaboration_id": str(collaboration.id),
                        "delegation_task_id": str(task_id),
                        "agent_id": definition.agent_id,
                        "total_tokens": usage.total_tokens,
                    },
                )
            await session.commit()
        logger.info(
            "multi_agent_task_completed",
            extra={
                "fields": {
                    "collaboration_id": str(collaboration.id),
                    "delegation_task_id": str(task_id),
                    "agent_id": definition.agent_id,
                    "agent_execution_id": str(execution.id),
                    "token_usage": usage.total_tokens,
                }
            },
        )
        return {"task_id": str(task_id), "status": "completed", "output_ref": str(task_id), "retryable": False}

    async def aggregate(self, collaboration_id: UUID) -> dict:
        async with self.session_factory() as session:
            repository = MultiAgentRepository(session)
            tasks = await repository.list_tasks(collaboration_id)
            items = [
                {
                    "task_id": str(task.id),
                    "task_key": task.task_key,
                    "agent_id": task.assigned_agent_id,
                    "status": task.status,
                    "output": task.output_payload,
                    "error": (
                        {"code": task.error_code, "message": task.error_message}
                        if task.error_code
                        else None
                    ),
                }
                for task in tasks
            ]
            aggregation = self.aggregator.aggregate(items)
            for conflict in aggregation.conflicts:
                await repository.create_conflict(
                    collaboration_id=collaboration_id,
                    conflict_type=conflict.conflict_type,
                    field_path=conflict.field_path,
                    candidate_payloads=conflict.candidates,
                    status=ConflictStatus.HUMAN_REQUIRED.value,
                )
            collaboration = await repository.get_collaboration(collaboration_id)
            if collaboration is not None and collaboration.workflow_id is not None:
                await WorkflowRepository(session).append_event(
                    workflow_id=collaboration.workflow_id,
                    event_type=WorkflowEventType.MULTI_AGENT_AGGREGATED,
                    request_id="multi-agent-aggregate",
                    summary="Multi-Agent 子任务结果已完成确定性聚合",
                    event_data={
                        "collaboration_id": str(collaboration_id),
                        "successful_count": aggregation.result["successful_count"],
                        "failed_count": aggregation.result["failed_count"],
                        "conflict_count": len(aggregation.conflicts),
                    },
                )
            await session.commit()
            return aggregation.result

    async def review(self, collaboration_id: UUID, aggregate_result: dict) -> dict:
        # 重新聚合以得到类型化冲突列表，避免信任 Checkpoint 中的客户端可控内容。
        async with self.session_factory() as session:
            repository = MultiAgentRepository(session)
            collaboration = await repository.get_collaboration(collaboration_id)
            if collaboration is None:
                raise LookupError("collaboration does not exist")
            if collaboration.cancel_requested_at is not None:
                await repository.update_collaboration(
                    collaboration_id,
                    status=CollaborationStatus.CANCELLED.value,
                    completed_at=datetime.now(UTC),
                )
                await session.commit()
                return {
                    "decision": "cancelled",
                    "confidence": 1.0,
                    "reasons": ["协作已收到取消请求"],
                    "missing_fields": [],
                }
            tasks = await repository.list_tasks(collaboration_id)
            aggregation = self.aggregator.aggregate(
                [
                    {"task_id": str(item.id), "status": item.status, "output": item.output_payload}
                    for item in tasks
                ]
            )
            review = self.reviewer.review(aggregation)
            target = (
                CollaborationStatus.AWAITING_APPROVAL
                if review.decision == "human_required"
                else (
                    CollaborationStatus.COMPLETED
                    if review.decision == "pass"
                    else CollaborationStatus.FAILED
                )
            )
            values = {"status": target.value}
            if target == CollaborationStatus.COMPLETED:
                values.update(result_payload=aggregate_result, completed_at=datetime.now(UTC))
            elif target == CollaborationStatus.FAILED:
                values.update(
                    error_code="MULTI_AGENT_REVIEW_FAILED",
                    error_message="; ".join(review.reasons)[:2000],
                    completed_at=datetime.now(UTC),
                )
            elif target == CollaborationStatus.AWAITING_APPROVAL:
                # 冲突候选已经过脱敏且必须对任务所有者可见，不能只返回一个计数。
                values["result_payload"] = aggregate_result
            await repository.update_collaboration(collaboration_id, **values)
            collaboration = await repository.get_collaboration(collaboration_id)
            if collaboration is not None and collaboration.workflow_id is not None:
                await WorkflowRepository(session).append_event(
                    workflow_id=collaboration.workflow_id,
                    event_type=WorkflowEventType.MULTI_AGENT_REVIEWED,
                    request_id="multi-agent-review",
                    summary="Multi-Agent 聚合结果已完成审查",
                    event_data={
                        "collaboration_id": str(collaboration_id),
                        "decision": review.decision,
                        "confidence": review.confidence,
                    },
                )
            await session.commit()
            return review.model_dump(mode="json")

    async def finalize_after_approval(
        self, collaboration_id: UUID, aggregate_result: dict, decision: dict
    ) -> dict:
        approved = decision.get("decision") == "approve"
        async with self.session_factory() as session:
            repository = MultiAgentRepository(session)
            await repository.update_collaboration(
                collaboration_id,
                status=(
                    CollaborationStatus.COMPLETED.value
                    if approved
                    else CollaborationStatus.FAILED.value
                ),
                result_payload=aggregate_result if approved else None,
                error_code=None if approved else "MULTI_AGENT_APPROVAL_REJECTED",
                error_message=None if approved else "Human reviewer rejected the result",
                completed_at=datetime.now(UTC),
            )
            await session.commit()
        return {
            **aggregate_result,
            "approval": decision,
            "status": "completed" if approved else "failed",
        }
