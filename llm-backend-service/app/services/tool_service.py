"""Phase 5 工具增强聊天：驱动模型、执行受控工具并继续生成最终答案。"""

import time
from dataclasses import asdict, replace
from typing import Any
from uuid import uuid4

from app.core.exceptions import AppError
from app.llm.exceptions import ProviderError
from app.llm.model_router import ModelRouter
from app.llm.types import LLMResponse, TokenUsage
from app.schemas.chat import ChatRequest, ToolChatResponse, ToolExecutionView
from app.services.chat_service import ChatService
from app.tools.executor import ToolExecutor
from app.tools.registry import ToolRegistry
from app.tools.types import (
    ToolContext,
    ToolExecutionPolicy,
    ToolExecutionResult,
    ToolPermissionContext,
)


class ToolService:
    """实现 Responses Function Calling 循环，并把模型与本地函数隔离开。"""

    def __init__(
        self,
        *,
        chat: ChatService,
        router: ModelRouter,
        registry: ToolRegistry,
    ) -> None:
        self.chat = chat
        self.router = router
        self.registry = registry
        self.settings = chat.settings
        self.executor = ToolExecutor(
            registry,
            policy=ToolExecutionPolicy(
                timeout_seconds=self.settings.tool_timeout_seconds,
                max_concurrency=self.settings.tool_max_concurrency,
                max_batch_calls=self.settings.tool_max_calls,
                max_result_bytes=self.settings.tool_max_result_bytes,
            ),
        )

    @staticmethod
    def _add_usage(total: TokenUsage, current: TokenUsage) -> TokenUsage:
        """聚合一次工具对话中多次模型请求的真实 Usage。"""

        return TokenUsage(
            input_tokens=total.input_tokens + current.input_tokens,
            output_tokens=total.output_tokens + current.output_tokens,
            total_tokens=total.total_tokens + current.total_tokens,
        )

    async def _persist_tool_round(
        self,
        *,
        request: ChatRequest,
        response: LLMResponse,
        results: tuple[ToolExecutionResult, ...],
    ) -> None:
        """保存模型调用意图和执行结果。

        每轮单独提交，因此后续模型调用失败时也能保留已经完成的审计证据。
        """

        await self.chat.messages.create(
            conversation_id=request.conversation_id,
            role="assistant",
            message_type="tool_call",
            content={
                "type": "tool_calls",
                "provider_response_id": response.provider_response_id,
                "calls": [asdict(call) for call in response.tool_calls],
            },
        )
        await self.chat.messages.create(
            conversation_id=request.conversation_id,
            role="tool",
            message_type="tool_result",
            content={
                "type": "tool_results",
                "results": [asdict(result) for result in results],
            },
        )
        await self.chat.conversations.touch(request.conversation_id)
        await self.chat.session.commit()

    @staticmethod
    def _function_outputs(
        executor: ToolExecutor,
        results: tuple[ToolExecutionResult, ...],
    ) -> list[dict[str, Any]]:
        """生成 Responses API 要求的 function_call_output 输入项。"""

        return [
            {
                "type": "function_call_output",
                "call_id": result.call_id,
                "output": executor.model_output(result),
            }
            for result in results
        ]

    async def send(self, *, user_id: str, request: ChatRequest) -> ToolChatResponse:
        """执行工具调用循环，直到模型返回最终文本或触发安全上限。"""

        window, user_message = await self.chat.prepare(user_id=user_id, request=request)
        configured_names = set(self.settings.tool_allowed_names)
        permission_context = ToolPermissionContext(
            user_id=user_id,
            conversation_id=request.conversation_id,
        )
        available_tools = self.registry.list_tools(
            permission_context,
            configured_names,
        )
        # 同一份动态权限结果既决定模型可见 Schema，也作为 Executor 白名单，防止
        # 模型伪造一个未展示/未授权的工具名绕过 Registry 筛选。
        allowed_names = {tool.name for tool in available_tools}
        schemas = self.registry.get_schemas(permission_context, allowed_names)
        if not schemas:
            raise AppError(
                "NO_TOOLS_AVAILABLE",
                "No allowed tools are available",
                status_code=503,
            )

        generation = replace(
            self.chat.generation_request(request, window),
            tools=schemas,
            tool_choice="auto",
            parallel_tool_calls=True,
        )
        current_input = (
            list(generation.input)
            if isinstance(generation.input, list)
            else generation.input
        )
        llm_request_id = str(uuid4())
        started = time.perf_counter()
        aggregate = TokenUsage()
        executions: list[ToolExecutionResult] = []
        rounds = 0

        try:
            while True:
                response = await self.router.generate(
                    replace(generation, input=current_input),
                    scenario="tool",
                    requested_model=request.model,
                )
                aggregate = self._add_usage(aggregate, response.usage)
                if not response.tool_calls:
                    break
                if rounds >= self.settings.tool_max_rounds:
                    raise AppError(
                        "TOOL_MAX_ROUNDS_EXCEEDED",
                        "The model exceeded the tool round limit",
                        status_code=409,
                        details={"max_rounds": self.settings.tool_max_rounds},
                    )
                if len(executions) + len(response.tool_calls) > self.settings.tool_max_calls:
                    raise AppError(
                        "TOOL_MAX_CALLS_EXCEEDED",
                        "The model exceeded the tool call limit",
                        status_code=409,
                        details={"max_calls": self.settings.tool_max_calls},
                    )

                results = await self.executor.execute_many(
                    response.tool_calls,
                    context=ToolContext(
                        user_id=user_id,
                        conversation_id=request.conversation_id,
                    ),
                    allowed_names=allowed_names,
                )
                executions.extend(results)
                rounds += 1
                await self._persist_tool_round(
                    request=request,
                    response=response,
                    results=results,
                )
                if not isinstance(current_input, list):
                    current_input = [{"role": "user", "content": current_input}]
                current_input = [
                    *current_input,
                    *response.output_items,
                    *self._function_outputs(self.executor, results),
                ]
        except ProviderError as error:
            await self.chat.record_failure(
                user_id=user_id,
                request=request,
                llm_request_id=llm_request_id,
                started=started,
                error=error,
            )
            raise self.chat.public_provider_error(error) from error

        completed = replace(response, usage=aggregate)
        base = await self.chat.persist_success(
            user_id=user_id,
            request=request,
            user_message=user_message,
            window=window,
            response=completed,
            llm_request_id=llm_request_id,
            latency_ms=round((time.perf_counter() - started) * 1000),
        )
        return ToolChatResponse(
            **base.model_dump(),
            tool_executions=[ToolExecutionView(**asdict(item)) for item in executions],
        )
