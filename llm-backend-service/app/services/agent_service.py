"""Agent API 业务编排：配置收敛、持久化、后台执行、事件广播和取消。"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import (
    AgentConfig,
    AgentContext,
    AgentEvent,
    AgentMessage,
    AgentMessageKind,
    AgentResult,
    AgentRuntime,
)
from app.agent.persistence import AgentStatePersistenceService
from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.monitoring import MetricsRegistry
from app.models.agent_task import AgentExecutionEvent, AgentTask
from app.memory.hooks import AgentMemoryHook
from app.repositories.agent_state_repository import AgentStateRepository
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.knowledge_base_repository import KnowledgeBaseRepository
from app.schemas.agent import AgentRunRequest
from app.security.context import SecurityContext

logger = logging.getLogger(__name__)
SessionFactory = Callable[[], AsyncIterator[AsyncSession]]
MemoryHookFactory = Callable[[AsyncSession, Settings, MetricsRegistry | None], AgentMemoryHook]
_END = object()


class AgentTaskManager:
    """维护当前进程的后台任务与 SSE 订阅者。

    这里是明确的单进程能力：数据库保存最终事实，内存广播负责低延迟推送；多 Worker
    之间不会虚构实时广播或可靠取消，后续需要 Redis Stream/PubSub 或任务队列。
    """

    def __init__(
        self,
        *,
        runtime: AgentRuntime,
        session_factory: Callable,
        metrics: MetricsRegistry | None = None,
        settings: Settings | None = None,
        memory_hook_factory: MemoryHookFactory | None = None,
    ) -> None:
        self.runtime = runtime
        self.session_factory = session_factory
        self.metrics = metrics
        self.settings = settings
        self.memory_hook_factory = memory_hook_factory
        self._tasks: dict[UUID, asyncio.Task[None]] = {}
        self._subscribers: dict[UUID, set[asyncio.Queue[object]]] = {}

    @property
    def active_task_ids(self) -> frozenset[UUID]:
        return frozenset(self._tasks)

    async def start(
        self,
        *,
        context: AgentContext,
        config: AgentConfig,
        request_id: str,
        task_id: UUID,
        original_context: AgentContext | None = None,
        security_context: SecurityContext | None = None,
    ) -> asyncio.Queue[object]:
        queue = self.subscribe(task_id)
        ready: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(
            self._run(
                context=context,
                config=config,
                request_id=request_id,
                task_id=task_id,
                original_context=original_context or context,
                security_context=security_context,
                ready=ready,
            ),
            name=f"agent-{task_id}",
        )
        self._tasks[task_id] = task
        try:
            await ready
        except BaseException:
            self.unsubscribe(task_id, queue)
            raise
        return queue

    def subscribe(self, task_id: UUID) -> asyncio.Queue[object]:
        queue: asyncio.Queue[object] = asyncio.Queue(maxsize=256)
        self._subscribers.setdefault(task_id, set()).add(queue)
        return queue

    def unsubscribe(self, task_id: UUID, queue: asyncio.Queue[object]) -> None:
        subscribers = self._subscribers.get(task_id)
        if subscribers is None:
            return
        subscribers.discard(queue)
        if not subscribers:
            self._subscribers.pop(task_id, None)

    def cancel(self, task_id: UUID) -> bool:
        return self.runtime.cancel(task_id)

    async def close(self) -> None:
        """应用退出时取消并回收当前进程的后台任务。"""

        tasks = list(self._tasks.values())
        for task_id in tuple(self._tasks):
            self.runtime.cancel(task_id)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(
        self,
        *,
        context: AgentContext,
        config: AgentConfig,
        request_id: str,
        task_id: UUID,
        ready: asyncio.Future[None],
        original_context: AgentContext,
        security_context: SecurityContext | None,
    ) -> None:
        published_sequence = 0
        started = time.perf_counter()
        terminal_status: str | None = None
        try:
            async with self.session_factory() as session:
                persistence = AgentStatePersistenceService(session)

                async def persist_and_publish(state):
                    nonlocal published_sequence
                    await persistence.persist(
                        state,
                        security_context.tenant_id
                        if security_context is not None
                        else "dev-tenant",
                    )
                    if not ready.done():
                        ready.set_result(None)
                    for event in state.execution_events:
                        if event.sequence > published_sequence:
                            self._publish(task_id, event)
                            published_sequence = event.sequence

                result = await self.runtime.run(
                    context=context,
                    config=config,
                    request_id=request_id,
                    task_id=task_id,
                    state_sink=persist_and_publish,
                    security_context=security_context,
                )
                terminal_status = result.status.value
                memory_hook = self.create_memory_hook(session)
                if memory_hook is not None:
                    await memory_hook.after_run(
                        original_context=original_context,
                        result=result,
                        request_id=request_id,
                    )
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(exc)
            if not isinstance(exc, asyncio.CancelledError):
                logger.exception(
                    "agent_background_task_failed",
                    extra={"fields": {"task_id": str(task_id), "request_id": request_id}},
                )
        finally:
            if self.metrics is not None and terminal_status is not None:
                self.metrics.agent_finished(
                    status=terminal_status, seconds=time.perf_counter() - started
                )
            self._publish(task_id, _END)
            self._tasks.pop(task_id, None)

    def create_memory_hook(self, session: AsyncSession) -> AgentMemoryHook | None:
        """Hook 必须绑定调用方自己的 Session，尤其不能跨到后台任务复用。"""

        if self.settings is None or self.memory_hook_factory is None:
            return None
        return self.memory_hook_factory(session, self.settings, self.metrics)

    def _publish(self, task_id: UUID, item: object) -> None:
        for queue in tuple(self._subscribers.get(task_id, ())):
            try:
                queue.put_nowait(item)
            except asyncio.QueueFull:
                # 慢订阅者可通过 events 分页补齐；不能让它反向阻塞 Agent 执行。
                logger.warning(
                    "agent_sse_subscriber_lagged",
                    extra={"fields": {"task_id": str(task_id)}},
                )


class AgentService:
    """Controller 保持薄层，本服务负责所有业务校验与编排。"""

    def __init__(
        self,
        *,
        session: AsyncSession,
        runtime: AgentRuntime,
        manager: AgentTaskManager,
        settings: Settings,
    ) -> None:
        self.session = session
        self.runtime = runtime
        self.manager = manager
        self.settings = settings
        self.persistence = AgentStatePersistenceService(session)
        self.repository = AgentStateRepository(session)

    async def run(
        self, *, user_id: str, request_id: str, payload: AgentRunRequest,
        security_context: SecurityContext | None = None,
    ) -> AgentResult:
        context, config = await self._build(
            user_id, payload, streaming=False,
            tenant_id=security_context.tenant_id if security_context else "dev-tenant",
        )
        original_context = context
        memory_hook = self.manager.create_memory_hook(self.session)
        if memory_hook is not None:
            context = (await memory_hook.before_run(context, request_id=request_id)).context
        started = time.perf_counter()
        result = await self.runtime.run(
            context=context,
            config=config,
            request_id=request_id,
            state_sink=(
                lambda state: self.persistence.persist(
                    state,
                    security_context.tenant_id
                    if security_context is not None
                    else "dev-tenant",
                )
            ),
            security_context=security_context,
        )
        if self.manager.metrics is not None:
            self.manager.metrics.agent_finished(
                status=result.status.value, seconds=time.perf_counter() - started
            )
        if memory_hook is not None:
            await memory_hook.after_run(
                original_context=original_context,
                result=result,
                request_id=request_id,
            )
        return result

    async def start_stream(
        self, *, user_id: str, request_id: str, payload: AgentRunRequest,
        security_context: SecurityContext | None = None,
    ) -> tuple[UUID, asyncio.Queue[object]]:
        context, config = await self._build(
            user_id, payload, streaming=True,
            tenant_id=security_context.tenant_id if security_context else "dev-tenant",
        )
        original_context = context
        memory_hook = self.manager.create_memory_hook(self.session)
        if memory_hook is not None:
            context = (await memory_hook.before_run(context, request_id=request_id)).context
        task_id = uuid4()
        queue = await self.manager.start(
            context=context,
            config=config,
            request_id=request_id,
            task_id=task_id,
            original_context=original_context,
            security_context=security_context,
        )
        return task_id, queue

    async def get_task(
        self, task_id: UUID, user_id: str, tenant_id: str = "dev-tenant"
    ) -> AgentTask:
        task = await self.persistence.get_task(task_id, user_id, tenant_id)
        if task is None:
            raise self._not_found()
        return task

    async def list_tasks(
        self, user_id: str, tenant_id: str = "dev-tenant", *, limit: int = 50, offset: int = 0
    ) -> tuple[list[AgentTask], int]:
        return await self.persistence.list_tasks(
            user_id, tenant_id, limit=limit, offset=offset
        )

    async def list_events(
        self,
        task_id: UUID,
        user_id: str,
        tenant_id: str = "dev-tenant",
        *,
        after_sequence: int,
        limit: int,
    ) -> list[AgentExecutionEvent]:
        await self.get_task(task_id, user_id, tenant_id)
        return await self.persistence.list_events(
            task_id, user_id, tenant_id,
            after_sequence=after_sequence, limit=limit
        )

    async def cancel(
        self, *, task_id: UUID, user_id: str, request_id: str,
        tenant_id: str = "dev-tenant",
    ) -> tuple[AgentTask, bool]:
        task = await self.get_task(task_id, user_id, tenant_id)
        if task.status in {"completed", "failed", "cancelled"}:
            return task, False
        await self.repository.mark_cancel_requested(task_id, user_id, tenant_id)
        await self.session.commit()
        signalled = self.manager.cancel(task_id)
        await self.session.refresh(task)
        return task, signalled

    async def stream_events(
        self, *, task_id: UUID, queue: asyncio.Queue[object]
    ) -> AsyncIterator[AgentEvent]:
        try:
            while True:
                item = await queue.get()
                if item is _END:
                    return
                if isinstance(item, AgentEvent):
                    yield item
        finally:
            # 断开 SSE 只移除订阅，不取消底层任务。
            self.manager.unsubscribe(task_id, queue)

    async def _build(
        self, user_id: str, payload: AgentRunRequest, *, streaming: bool,
        tenant_id: str = "dev-tenant",
    ) -> tuple[AgentContext, AgentConfig]:
        if payload.conversation_id is not None:
            conversation = await ConversationRepository(self.session).get_for_user(
                payload.conversation_id, user_id
            )
            if conversation is None:
                raise AppError(
                    "CONVERSATION_NOT_FOUND", "Conversation not found", status_code=404
                )
        requested_tools = payload.allowed_tools or self.settings.tool_allowed_names
        allowed = tuple(
            name for name in requested_tools if name in self.settings.tool_allowed_names
        )
        if len(allowed) != len(requested_tools):
            raise AppError(
                "AGENT_TOOL_NOT_ALLOWED",
                "One or more requested tools are not allowed",
                status_code=403,
            )
        metadata = {}
        trusted_history: tuple[AgentMessage, ...] = ()
        if payload.knowledge_base_id is not None:
            knowledge_base = await KnowledgeBaseRepository(self.session).get_for_owner(
                payload.knowledge_base_id, user_id, tenant_id
            )
            if knowledge_base is None:
                # 与知识库 API 一样，不区分不存在和属于其他用户。
                raise AppError(
                    "KNOWLEDGE_BASE_NOT_FOUND",
                    "Knowledge base not found",
                    status_code=404,
                )
            metadata["knowledge_base_id"] = str(payload.knowledge_base_id)
            trusted_history = (
                AgentMessage(
                    kind=AgentMessageKind.INPUT,
                    role="system",
                    content=(
                        "本次任务允许使用的知识库 ID 是 "
                        f"{payload.knowledge_base_id}。调用 knowledge_search 时必须使用该 ID。"
                    ),
                ),
            )
        context = AgentContext(
            user_id=user_id,
            original_input=payload.input,
            conversation_id=payload.conversation_id,
            conversation_history=trusted_history,
            allowed_tool_names=allowed,
            metadata=metadata,
        )
        config = AgentConfig(
            max_steps=min(payload.max_steps or self.settings.agent_max_steps, self.settings.agent_max_steps),
            max_tool_calls=min(
                payload.max_tool_calls or self.settings.agent_max_tool_calls,
                self.settings.agent_max_tool_calls,
            ),
            timeout_seconds=min(
                payload.timeout_seconds or self.settings.agent_timeout_seconds,
                self.settings.agent_timeout_seconds,
            ),
            max_retries=self.settings.agent_max_retries,
            max_plan_steps=self.settings.agent_max_plan_steps,
            max_replans=self.settings.agent_max_replans,
            enable_planning=payload.enable_planning,
            enable_streaming=streaming,
            model=payload.model,
            temperature=payload.temperature,
        )
        return context, config

    @staticmethod
    def _not_found() -> AppError:
        # 不区分“不存在”和“不属于当前用户”，避免枚举其他用户任务。
        return AppError("AGENT_TASK_NOT_FOUND", "Agent task not found", status_code=404)
