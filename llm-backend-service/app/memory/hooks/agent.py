"""在不修改 Agent Runtime 核心循环的前提下接入 Memory。"""

import logging
import time
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import AgentContext, AgentMessage, AgentMessageKind, AgentResult
from app.agent.core import AgentStatus
from app.core.config import Settings
from app.core.monitoring import MetricsRegistry
from app.memory.classification import MemoryClassifier, MemoryPolicy
from app.memory.context import MemoryContextBuilder
from app.memory.core import MemoryScope, MemorySourceReference, MemorySourceType
from app.memory.extraction import (
    ExtractionInput,
    ExtractionMessage,
    ExtractionPolicy,
    MemoryExtractor,
)
from app.memory.extraction.factory import get_memory_extractor
from app.memory.management import (
    MemoryActorType,
    MemoryManagementCommand,
)
from app.memory.management.factory import build_memory_manager
from app.memory.management.manager import MemoryManager
from app.memory.retrieval import MemoryRetrievalMode, MemoryRetrievalQuery, MemoryRetriever
from app.memory.retrieval.factory import build_memory_retriever
from app.memory.storage import MemorySaveCommand

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AgentMemoryPreparation:
    """pre-hook 的结果；不把 Memory 正文放进 metadata 或日志。"""

    context: AgentContext
    retrieved_count: int = 0
    included_count: int = 0


class AgentMemoryHook:
    """Agent 执行前检索、执行后提取与策略保存的尽力而为 Hook。"""

    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        metrics: MetricsRegistry | None = None,
        extractor: MemoryExtractor | None = None,
        retriever: MemoryRetriever | None = None,
        manager: MemoryManager | None = None,
        classifier: MemoryClassifier | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.metrics = metrics
        self.extractor = extractor or get_memory_extractor()
        self.retriever = retriever or build_memory_retriever(session, settings)
        self.manager = manager or build_memory_manager(session, settings)
        self.classifier = classifier or MemoryClassifier(
            MemoryPolicy.from_settings(settings)
        )
        self.context_builder = MemoryContextBuilder(
            max_items=min(8, settings.memory_retrieval_max_top_k),
            minimum_relevance=settings.memory_retrieval_minimum_relevance,
        )

    async def before_run(
        self, context: AgentContext, *, request_id: str
    ) -> AgentMemoryPreparation:
        """检索用户级及当前会话级 Memory，并追加一条安全 system 消息。"""

        started = time.perf_counter()
        result_count = 0
        try:
            setting = await self.manager.get_user_setting(context.user_id)
            scopes = (MemoryScope.USER,)
            if context.conversation_id is not None:
                scopes = (MemoryScope.USER, MemoryScope.SESSION)
            response = await self.retriever.retrieve(
                MemoryRetrievalQuery(
                    user_id=context.user_id,
                    request_id=request_id,
                    query=context.original_input,
                    conversation_id=context.conversation_id,
                    scopes=scopes,
                    mode=MemoryRetrievalMode.HYBRID,
                )
            )
            result_count = len(response.results)
            memory_context = self.context_builder.build(
                response.results,
                token_budget=min(
                    setting.context_token_budget,
                    self.settings.memory_user_context_token_budget_max,
                ),
            )
            if not memory_context.text:
                return AgentMemoryPreparation(
                    context=context, retrieved_count=result_count
                )
            message = AgentMessage(
                kind=AgentMessageKind.INPUT,
                role="system",
                content=memory_context.text,
            )
            return AgentMemoryPreparation(
                context=context.model_copy(
                    update={
                        "conversation_history": (
                            *context.conversation_history,
                            message,
                        )
                    }
                ),
                retrieved_count=result_count,
                included_count=memory_context.included_count,
            )
        except Exception:
            # Memory 是增强能力，故障不能把本可完成的 Agent 主任务改成失败。
            await self.session.rollback()
            logger.warning(
                "agent_memory_retrieval_failed",
                extra={
                    "fields": {
                        "request_id": request_id,
                        "error_type": "memory_retrieval_error",
                    }
                },
            )
            return AgentMemoryPreparation(context=context)
        finally:
            if self.metrics is not None:
                self.metrics.memory_retrieval_finished(
                    seconds=time.perf_counter() - started,
                    result_count=result_count,
                )

    async def after_run(
        self,
        *,
        original_context: AgentContext,
        result: AgentResult,
        request_id: str,
    ) -> None:
        """从成功任务的用户输入和最终回答中提取候选，并交给统一 Manager。"""

        if (
            result.status is not AgentStatus.COMPLETED
            or result.final_answer is None
            or original_context.conversation_id is None
        ):
            return
        started = time.perf_counter()
        try:
            user_message_id = uuid4()
            extraction = await self.extractor.extract(
                ExtractionInput(
                    user_id=original_context.user_id,
                    conversation_id=original_context.conversation_id,
                    messages=(
                        ExtractionMessage(
                            message_id=user_message_id,
                            role="user",
                            content=original_context.original_input,
                        ),
                        ExtractionMessage(
                            message_id=uuid4(),
                            role="assistant",
                            content=result.final_answer,
                        ),
                    ),
                    policy=ExtractionPolicy(
                        max_messages=min(2, self.settings.memory_extraction_max_messages),
                        max_candidates=self.settings.memory_extraction_max_candidates,
                        max_input_chars=self.settings.memory_extraction_max_input_chars,
                    ),
                )
            )
            if self.metrics is not None and extraction.rejections:
                self.metrics.memory_rejected(len(extraction.rejections))

            for candidate in extraction.candidates:
                decision = self.classifier.classify(candidate)
                if not decision.should_save:
                    if self.metrics is not None:
                        self.metrics.memory_rejected()
                    continue
                write = await self.manager.save_candidate(
                    MemoryManagementCommand(
                        save=MemorySaveCommand(
                            user_id=original_context.user_id,
                            conversation_id=(
                                original_context.conversation_id
                                if decision.memory_scope is MemoryScope.SESSION
                                else None
                            ),
                            decision=decision,
                            source_type=MemorySourceType.AGENT,
                            source_reference=MemorySourceReference(
                                agent_task_id=result.task_id,
                                request_id=request_id,
                            ),
                        ),
                        request_id=request_id,
                        actor_type=MemoryActorType.AGENT,
                        automatic=True,
                        correction=candidate.correction,
                        # 仅模型候选中由服务端证据规则确认的明确纠正可自动替换旧版本。
                        confirmed=candidate.correction,
                    )
                )
                if self.metrics is not None:
                    self.metrics.memory_write_finished(write.action.value)
        except Exception:
            await self.session.rollback()
            logger.warning(
                "agent_memory_extraction_failed",
                extra={
                    "fields": {
                        "request_id": request_id,
                        "task_id": str(result.task_id),
                        "error_type": "memory_extraction_error",
                    }
                },
            )
            if self.metrics is not None:
                self.metrics.memory_rejected()
        finally:
            if self.metrics is not None:
                self.metrics.memory_extraction_finished(
                    seconds=time.perf_counter() - started
                )


def build_agent_memory_hook(
    session: AsyncSession,
    settings: Settings,
    metrics: MetricsRegistry | None = None,
) -> AgentMemoryHook:
    """为请求或后台任务自己的 Session 构造 Hook。"""

    return AgentMemoryHook(session=session, settings=settings, metrics=metrics)
