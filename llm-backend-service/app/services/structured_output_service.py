"""Phase 6 结构化输出编排：严格 Schema 请求、解析、校验和持久化。"""

import json
import time
from dataclasses import replace
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from app.core.exceptions import AppError
from app.llm.exceptions import ProviderError
from app.llm.model_router import ModelRouter
from app.llm.types import LLMResponse
from app.schemas.chat import UsageView
from app.schemas.structured import (
    OrderAnalysis,
    StructuredChatRequest,
    StructuredChatResponse,
)
from app.services.chat_service import ChatService
from app.services.context_service import ContextWindow


class StructuredOutputService:
    """让模型生成 OrderAnalysis，并在服务边界再次执行严格 Pydantic 校验。"""

    def __init__(self, *, chat: ChatService, router: ModelRouter) -> None:
        self.chat = chat
        self.router = router
        self.settings = chat.settings

    @staticmethod
    def parse_order_analysis(text: str) -> OrderAnalysis:
        """区分空输出、JSON 语法错误与业务 Schema 校验错误。"""

        if not text.strip():
            raise AppError(
                "STRUCTURED_OUTPUT_EMPTY",
                "The model returned no structured output",
                status_code=502,
            )
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            raise AppError(
                "STRUCTURED_OUTPUT_INVALID_JSON",
                "The model returned invalid JSON",
                status_code=502,
            ) from exc
        try:
            # strict 模式拒绝数字字符串等类型污染，同时接受 JSON 枚举字符串。
            return OrderAnalysis.model_validate_json(text, strict=True)
        except ValidationError as exc:
            raise AppError(
                "STRUCTURED_OUTPUT_VALIDATION_ERROR",
                "The model output does not match OrderAnalysis",
                status_code=502,
            ) from exc

    async def _record_invalid_output(
        self,
        *,
        user_id: str,
        request: StructuredChatRequest,
        request_id: str,
        started: float,
        error: AppError,
    ) -> None:
        """记录安全错误码，不保存可能包含敏感信息的原始模型输出。"""

        await self.chat.session.rollback()
        try:
            await self.chat.logs.save_failure(
                request_id=request_id,
                conversation_id=request.conversation_id,
                user_id=user_id,
                model=self.router.select_model(requested_model=request.model),
                latency_ms=round((time.perf_counter() - started) * 1000),
                error_message=error.code,
                status="invalid_output",
            )
            await self.chat.session.commit()
        except Exception:
            # 记账失败不能覆盖真正的结构化输出错误。
            await self.chat.session.rollback()

    async def _persist_success(
        self,
        *,
        user_id: str,
        request: StructuredChatRequest,
        user_message: Any,
        window: ContextWindow,
        output: OrderAnalysis,
        response: LLMResponse,
        request_id: str,
        latency_ms: int,
    ) -> StructuredChatResponse:
        """将结构化消息与 Usage 放在同一事务中提交。"""

        assistant = await self.chat.messages.create(
            conversation_id=request.conversation_id,
            role="assistant",
            message_type="structured",
            content={
                "type": "structured",
                "schema": "order_analysis",
                "data": output.model_dump(mode="json"),
            },
            token_count=response.usage.output_tokens,
        )
        await self.chat.conversations.touch(request.conversation_id)
        await self.chat.token_manager.record(
            request_id=request_id,
            user_id=user_id,
            conversation_id=str(request.conversation_id),
            model=response.model,
            usage=response.usage,
            latency_ms=latency_ms,
        )
        await self.chat.session.commit()
        return StructuredChatResponse(
            conversation_id=request.conversation_id,
            user_message_id=user_message.id,
            assistant_message_id=assistant.id,
            output=output,
            model=response.model,
            usage=UsageView.from_usage(response.usage),
            context_tokens=window.estimated_tokens,
            truncated_messages=window.truncated_messages,
        )

    async def send(
        self, *, user_id: str, request: StructuredChatRequest
    ) -> StructuredChatResponse:
        """执行一次与普通文本生成分离的 OrderAnalysis 结构化请求。"""

        effective_request = request.model_copy(
            update={
                "system_prompt": (
                    request.system_prompt
                    or self.settings.structured_default_system_prompt
                )
            }
        )
        window, user_message = await self.chat.prepare(
            user_id=user_id,
            request=effective_request,
            user_message_type="structured_input",
        )
        generation = replace(
            self.chat.generation_request(effective_request, window),
            text_format=OrderAnalysis.response_format(),
        )
        request_id = str(uuid4())
        started = time.perf_counter()
        try:
            response = await self.router.generate(
                generation,
                scenario="structured",
                requested_model=request.model,
            )
        except ProviderError as error:
            await self.chat.record_failure(
                user_id=user_id,
                request=effective_request,
                llm_request_id=request_id,
                started=started,
                error=error,
            )
            raise self.chat.public_provider_error(error) from error

        try:
            output = self.parse_order_analysis(response.text)
        except AppError as error:
            await self._record_invalid_output(
                user_id=user_id,
                request=request,
                request_id=request_id,
                started=started,
                error=error,
            )
            raise

        return await self._persist_success(
            user_id=user_id,
            request=request,
            user_message=user_message,
            window=window,
            output=output,
            response=response,
            request_id=request_id,
            latency_ms=round((time.perf_counter() - started) * 1000),
        )
