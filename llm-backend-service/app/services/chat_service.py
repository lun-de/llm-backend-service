"""多轮聊天业务编排：持久化消息、组装上下文、调用模型并记录 Usage。"""

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.llm.exceptions import ProviderError, ProviderResponseError
from app.llm.model_router import ModelRouter
from app.llm.token_manager import TokenManager
from app.llm.types import GenerationRequest, LLMResponse, StreamEventType
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.llm_log_repository import LLMLogRepository
from app.repositories.message_repository import MessageRepository
from app.schemas.chat import ChatRequest, ChatResponse, UsageView
from app.services.context_service import ContextService, ContextWindow
from app.services.conversation_service import ConversationService


@dataclass(frozen=True, slots=True)
class ChatStreamEvent:
    """Service 层的传输无关流事件，由 API 层再编码成 SSE。"""

    event: str
    data: dict[str, Any]


class ChatService:
    """持久化会话历史并调用 LLM，同时隔离 OpenAI SDK 具体类型。"""

    def __init__(
        self,
        *,
        session: AsyncSession,
        router: ModelRouter,
        settings: Settings,
        context_service: ContextService | None = None,
    ) -> None:
        self.session = session
        self.router = router
        self.settings = settings
        self.conversations = ConversationRepository(session)
        self.messages = MessageRepository(session)
        self.logs = LLMLogRepository(session)
        self.token_manager = TokenManager(sink=self.logs)
        self.context_service = context_service or ContextService(
            max_turns=settings.chat_context_max_turns,
            token_budget=settings.chat_context_token_budget,
        )

    async def _prepare(
        self,
        *,
        user_id: str,
        request: ChatRequest,
        user_message_type: str = "text",
    ) -> tuple[ContextWindow, Any]:
        """校验会话、组装调用前上下文，并先持久化用户消息。"""

        await ConversationService(self.session).require_owned(request.conversation_id, user_id)
        total = await self.messages.count_text_for_conversation(request.conversation_id)
        history = await self.messages.list_recent_text(
            request.conversation_id,
            limit=(self.settings.chat_context_max_turns * 2) + 2,
        )
        window = self.context_service.build(
            history=history,
            user_message=request.message,
            system_prompt=request.system_prompt or self.settings.chat_default_system_prompt,
            total_history_messages=total,
        )
        user_token_count = self.context_service.estimator.estimate(request.message)
        # 用户输入先独立提交：即使模型失败，仍保留用户真实发送过的内容以便审计和重试。
        user_message = await self.messages.create(
            conversation_id=request.conversation_id,
            role="user",
            content=self.context_service.text_content(request.message),
            message_type=user_message_type,
            token_count=user_token_count,
        )
        await self.conversations.touch(request.conversation_id)
        await self.session.commit()
        return window, user_message

    async def prepare(
        self,
        *,
        user_id: str,
        request: ChatRequest,
        user_message_type: str = "text",
    ) -> tuple[ContextWindow, Any]:
        """供普通聊天与工具聊天共用的公开准备入口。"""

        return await self._prepare(
            user_id=user_id,
            request=request,
            user_message_type=user_message_type,
        )

    def _generation_request(self, request: ChatRequest, window: ContextWindow) -> GenerationRequest:
        """把 Chat 请求翻译为 Provider 无关的 GenerationRequest。"""

        return GenerationRequest(
            model=request.model or self.settings.default_llm_model,
            input=window.input,
            instructions=request.system_prompt or self.settings.chat_default_system_prompt,
            temperature=request.temperature,
            max_output_tokens=(
                request.max_output_tokens or self.settings.chat_default_max_output_tokens
            ),
            metadata={"conversation_id": str(request.conversation_id)},
        )

    def generation_request(
        self, request: ChatRequest, window: ContextWindow
    ) -> GenerationRequest:
        """供更高阶编排服务复用统一的模型请求参数。"""

        return self._generation_request(request, window)

    async def _persist_success(
        self,
        *,
        user_id: str,
        request: ChatRequest,
        user_message: Any,
        window: ContextWindow,
        response: LLMResponse,
        llm_request_id: str,
        latency_ms: int,
        text: str | None = None,
    ) -> ChatResponse:
        """在同一事务中保存助手消息与成功 Usage，避免二者状态不一致。"""

        content = response.text if text is None else text
        assistant = await self.messages.create(
            conversation_id=request.conversation_id,
            role="assistant",
            content=self.context_service.text_content(content),
            token_count=response.usage.output_tokens,
        )
        await self.conversations.touch(request.conversation_id)
        await self.token_manager.record(
            request_id=llm_request_id,
            user_id=user_id,
            conversation_id=str(request.conversation_id),
            model=response.model,
            usage=response.usage,
            latency_ms=latency_ms,
        )
        await self.session.commit()
        return ChatResponse(
            conversation_id=request.conversation_id,
            user_message_id=user_message.id,
            assistant_message_id=assistant.id,
            content=content,
            model=response.model,
            usage=UsageView.from_usage(response.usage),
            context_tokens=window.estimated_tokens,
            truncated_messages=window.truncated_messages,
        )

    async def persist_success(self, **kwargs: Any) -> ChatResponse:
        """公开成功持久化能力，避免 ToolService 复制聊天事务逻辑。"""

        return await self._persist_success(**kwargs)

    async def _record_failure(
        self,
        *,
        user_id: str,
        request: ChatRequest,
        llm_request_id: str,
        started: float,
        error: ProviderError,
        status: str = "failed",
    ) -> None:
        """尽力记录标准化失败；日志写入失败不能覆盖原始 Provider 异常。"""

        await self.session.rollback()
        try:
            await self.logs.save_failure(
                request_id=llm_request_id,
                conversation_id=request.conversation_id,
                user_id=user_id,
                model=self.router.select_model(requested_model=request.model),
                latency_ms=round((time.perf_counter() - started) * 1000),
                error_message=f"{error.code}: {error}",
                status=status,
            )
            await self.session.commit()
        except Exception:
            # 这里故意吞掉“记录失败日志时的失败”，主流程仍应返回最初的模型错误。
            await self.session.rollback()

    async def record_failure(self, **kwargs: Any) -> None:
        """公开 Provider 失败记账能力，供 ToolService 统一错误处理。"""

        await self._record_failure(**kwargs)

    @staticmethod
    def _public_provider_error(error: ProviderError) -> AppError:
        """把内部 Provider 异常转换为稳定且不泄密的公共错误。"""

        status_code = 503 if error.retryable or error.code == "PROVIDER_CONFIGURATION_ERROR" else 502
        return AppError(
            "CHAT_PROVIDER_ERROR",
            "The model service could not complete the request",
            status_code=status_code,
            details={"provider_code": error.code, "retryable": error.retryable},
        )

    @staticmethod
    def public_provider_error(error: ProviderError) -> AppError:
        """把 Provider 异常转换为公共 API 错误。"""

        return ChatService._public_provider_error(error)

    async def send(self, *, user_id: str, request: ChatRequest) -> ChatResponse:
        """执行非流式聊天完整链路。"""

        window, user_message = await self._prepare(user_id=user_id, request=request)
        generation = self._generation_request(request, window)
        llm_request_id = str(uuid4())
        started = time.perf_counter()
        try:
            response = await self.router.generate(
                generation,
                scenario="chat",
                requested_model=request.model,
            )
        except ProviderError as error:
            await self._record_failure(
                user_id=user_id,
                request=request,
                llm_request_id=llm_request_id,
                started=started,
                error=error,
            )
            raise self._public_provider_error(error) from error
        return await self._persist_success(
            user_id=user_id,
            request=request,
            user_message=user_message,
            window=window,
            response=response,
            llm_request_id=llm_request_id,
            latency_ms=round((time.perf_counter() - started) * 1000),
        )

    async def stream(
        self, *, user_id: str, request: ChatRequest
    ) -> AsyncIterator[ChatStreamEvent]:
        """准备流式调用；准备阶段错误仍可使用正常 HTTP 状态码返回。"""

        window, user_message = await self._prepare(user_id=user_id, request=request)
        generation = self._generation_request(request, window)
        llm_request_id = str(uuid4())

        async def events() -> AsyncIterator[ChatStreamEvent]:
            """消费 Provider 事件并转换为统一 Chat 事件，完成后才保存助手消息。"""

            started = time.perf_counter()
            deltas: list[str] = []
            completed: LLMResponse | None = None
            yield ChatStreamEvent(
                "message_start",
                {
                    "conversation_id": str(request.conversation_id),
                    "user_message_id": str(user_message.id),
                },
            )
            try:
                async for event in self.router.stream(
                    generation,
                    scenario="chat",
                    requested_model=request.model,
                ):
                    if event.type == StreamEventType.TEXT_DELTA and event.delta is not None:
                        deltas.append(event.delta)
                        yield ChatStreamEvent("content_delta", {"delta": event.delta})
                    elif event.type == StreamEventType.COMPLETED:
                        completed = event.response
                if completed is None:
                    raise ProviderResponseError("Model stream ended without a completed response")
                result = await self._persist_success(
                    user_id=user_id,
                    request=request,
                    user_message=user_message,
                    window=window,
                    response=completed,
                    llm_request_id=llm_request_id,
                    latency_ms=round((time.perf_counter() - started) * 1000),
                    text="".join(deltas) or completed.text,
                )
                yield ChatStreamEvent(
                    "message_end", result.model_dump(mode="json")
                )
            except asyncio.CancelledError:
                # 客户端断开属于取消而非普通错误，必须继续向上传播以触发 Provider 清理。
                await self.session.rollback()
                raise
            except ProviderError as error:
                await self._record_failure(
                    user_id=user_id,
                    request=request,
                    llm_request_id=llm_request_id,
                    started=started,
                    error=error,
                )
                public = self._public_provider_error(error)
                yield ChatStreamEvent(
                    "error",
                    {
                        "code": public.code,
                        "message": public.message,
                        "details": public.details,
                    },
                )

        return events()
