"""Phase 11.8 Agent Memory Hook 的真实 Repository/Manager 多轮集成测试。"""

from datetime import UTC, datetime
from uuid import uuid4

from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import (
    AgentConfig,
    AgentContext,
    AgentExecutor,
    AgentResult,
    AgentRuntime,
    AgentStatus,
    AgentUsage,
    ExecutionController,
)
from app.core.config import Settings
from app.embedding.service import EmbeddingService
from app.memory.core import MemoryScope, MemoryStatus, MemoryType
from app.memory.extraction import ExtractionResult, MemoryCandidate
from app.memory.extraction.schemas import CandidateSourceReference
from app.memory.hooks import AgentMemoryHook
from app.memory.management import MemoryUserSettingUpdate
from app.memory.management.manager import MemoryManager
from app.memory.retrieval import MemoryRetriever
from app.memory.storage import MemoryEmbeddingService
from app.models.conversation import Conversation
from app.repositories.memory_repository import MemoryRepository
from app.services.agent_service import AgentTaskManager
from app.tools.executor import ToolExecutor
from app.tools.registry import ToolRegistry
from app.llm.types import LLMResponse, TokenUsage


class ScenarioExtractor:
    """受控测试 Extractor：验证 Hook 编排，不伪装成真实 Ollama。"""

    async def extract(self, request):
        text = next(item.content for item in request.messages if item.role == "user")
        source_id = next(
            item.message_id for item in request.messages if item.role == "user"
        )
        if "这次" in text:
            content = "这次查询订单时使用前天作为业务日期"
            scope = MemoryScope.SESSION
            correction = False
        elif "前天" in text:
            content = "查询订单时以后默认使用前天作为业务日期"
            scope = MemoryScope.USER
            correction = True
        elif "昨天" in text:
            content = "查询订单时以后默认使用昨天作为业务日期"
            scope = MemoryScope.USER
            correction = False
        else:
            return ExtractionResult(
                conversation_id=request.conversation_id, candidates=()
            )
        candidate = MemoryCandidate(
            content=content,
            memory_type=MemoryType.PREFERENCE,
            memory_scope=scope,
            importance_score=0.95,
            confidence_score=0.95,
            evidence=text,
            source_reference=CandidateSourceReference(
                conversation_id=request.conversation_id,
                message_ids=(source_id,),
            ),
            suggested_expiration=None,
            explicit_remember=False,
            correction=correction,
            uncertain=False,
            automatic_save_allowed=True,
        )
        return ExtractionResult(
            conversation_id=request.conversation_id,
            candidates=(candidate,),
        )


def result(context: AgentContext) -> AgentResult:
    now = datetime.now(UTC)
    return AgentResult(
        task_id=uuid4(),
        user_id=context.user_id,
        conversation_id=context.conversation_id,
        status=AgentStatus.COMPLETED,
        final_answer="订单查询已完成",
        current_step=1,
        tool_call_count=0,
        usage=AgentUsage(input_tokens=1, output_tokens=1, total_tokens=2),
        event_count=3,
        created_at=now,
        updated_at=now,
    )


async def test_five_turn_memory_flow_and_new_conversation_recall(
    db_session: AsyncSession,
    embedding_service: EmbeddingService,
) -> None:
    settings = Settings(app_env="test", _env_file=None)
    memory_embedding = MemoryEmbeddingService(
        embedding_service, provider_name="stub"
    )
    manager = MemoryManager(db_session, memory_embedding, settings)
    retriever = MemoryRetriever(db_session, memory_embedding, settings)
    hook = AgentMemoryHook(
        session=db_session,
        settings=settings,
        extractor=ScenarioExtractor(),
        manager=manager,
        retriever=retriever,
    )
    first_conversation = Conversation(user_id="memory-user", title="第一轮")
    second_conversation = Conversation(user_id="memory-user", title="新会话")
    db_session.add_all((first_conversation, second_conversation))
    await db_session.flush()
    first_conversation_id = first_conversation.id
    second_conversation_id = second_conversation.id
    await db_session.commit()
    setting = await manager.get_user_setting("memory-user")
    await manager.update_user_setting(
        user_id="memory-user",
        update=MemoryUserSettingUpdate(
            expected_version=setting.version,
            memory_enabled=True,
            auto_extract_enabled=True,
            allowed_types=setting.allowed_types,
            short_term_ttl_seconds=setting.short_term_ttl_seconds,
            retrieval_top_k=setting.retrieval_top_k,
            context_token_budget=setting.context_token_budget,
        ),
    )

    # 第一轮：形成“默认昨天”的长期偏好。
    turn1 = AgentContext(
        user_id="memory-user",
        conversation_id=first_conversation_id,
        original_input="以后订单默认用昨天",
    )
    await hook.after_run(
        original_context=turn1, result=result(turn1), request_id="turn-1"
    )

    # 第二轮：同一会话查询时，pre-hook 把长期偏好注入 Agent Context。
    turn2 = AgentContext(
        user_id="memory-user",
        conversation_id=first_conversation_id,
        original_input="查询订单数量",
    )
    prepared2 = await hook.before_run(turn2, request_id="turn-2")
    assert "默认使用昨天" in prepared2.context.conversation_history[-1].content

    # 第三轮：临时改前天只形成 Session Memory，不修改长期偏好。
    turn3 = turn2.model_copy(update={"original_input": "这次改用前天"})
    await hook.after_run(
        original_context=turn3, result=result(turn3), request_id="turn-3"
    )
    active = await manager.list_memories(user_id="memory-user", limit=20)
    assert any(item.memory_scope is MemoryScope.USER and "昨天" in item.content for item in active)
    assert any(item.memory_scope is MemoryScope.SESSION and "前天" in item.content for item in active)

    # 第四轮：明确长期纠正，Manager 将旧的 User Memory 标记为 superseded。
    turn4 = turn2.model_copy(update={"original_input": "以后默认改前天"})
    await hook.after_run(
        original_context=turn4, result=result(turn4), request_id="turn-4"
    )
    repository = MemoryRepository(db_session)
    all_user = [
        *await repository.list_for_user(
            "memory-user", limit=20, offset=0, status=MemoryStatus.ACTIVE
        ),
        *await repository.list_for_user(
            "memory-user", limit=20, offset=0, status=MemoryStatus.SUPERSEDED
        ),
    ]
    assert any(item.status == MemoryStatus.SUPERSEDED.value and "昨天" in item.content for item in all_user)
    assert any(item.status == MemoryStatus.ACTIVE.value and "前天" in item.content and item.memory_scope == MemoryScope.USER.value for item in all_user)

    # 第五轮：新 Conversation 不会看到旧 Session Memory，但仍召回长期“默认前天”。
    turn5 = AgentContext(
        user_id="memory-user",
        conversation_id=second_conversation_id,
        original_input="查询订单数量",
    )
    prepared5 = await hook.before_run(turn5, request_id="turn-5")
    memory_text = prepared5.context.conversation_history[-1].content
    assert "以后默认使用前天" in memory_text
    assert "这次查询订单" not in memory_text


async def test_post_hook_failure_does_not_replace_agent_result(
    db_session: AsyncSession,
) -> None:
    class FailingExtractor:
        async def extract(self, request):
            raise RuntimeError("controlled failure")

    settings = Settings(app_env="test", _env_file=None)
    hook = AgentMemoryHook(
        session=db_session,
        settings=settings,
        extractor=FailingExtractor(),
    )
    context = AgentContext(
        user_id="memory-user",
        conversation_id=uuid4(),
        original_input="以后默认昨天",
    )
    completed = result(context)

    await hook.after_run(
        original_context=context,
        result=completed,
        request_id="failure-isolated",
    )

    assert completed.status is AgentStatus.COMPLETED


async def test_stream_manager_runs_post_hook_inside_background_session(
    db_session: AsyncSession,
) -> None:
    class Router:
        def select_model(self, **kwargs):
            return "test-model"

        async def generate(self, request, **kwargs):
            return LLMResponse(
                text="完成",
                model="test-model",
                provider_response_id="response",
                provider_request_id=None,
                usage=TokenUsage(1, 1, 2),
            )

    registry = ToolRegistry()
    runtime = AgentRuntime(
        executor=AgentExecutor(
            router=Router(),
            registry=registry,
            tool_executor=ToolExecutor(registry, timeout_seconds=1),
        ),
        controller=ExecutionController(),
    )
    used_sessions = []
    completed_tasks = []

    class RecordingHook:
        async def after_run(self, *, original_context, result, request_id):
            completed_tasks.append(result.task_id)

    def hook_factory(session, settings, metrics):
        used_sessions.append(session)
        return RecordingHook()

    @asynccontextmanager
    async def background_session():
        yield db_session

    manager = AgentTaskManager(
        runtime=runtime,
        session_factory=background_session,
        settings=Settings(app_env="test", _env_file=None),
        memory_hook_factory=hook_factory,
    )
    context = AgentContext(user_id="stream-user", original_input="执行")
    task_id = uuid4()
    queue = await manager.start(
        context=context,
        original_context=context,
        config=AgentConfig(),
        request_id="stream-memory",
        task_id=task_id,
    )
    await manager._tasks[task_id]
    manager.unsubscribe(task_id, queue)

    assert used_sessions == [db_session]
    assert completed_tasks == [task_id]
