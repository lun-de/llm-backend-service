"""OpenAI Responses API 适配器。

本模块负责 SDK 协议转换、有限重试和并发控制；不负责组装会话历史，也不写数据库。
"""

import asyncio
import inspect
import logging
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import openai
from openai import AsyncOpenAI

from app.core.config import Settings, get_settings
from app.llm.base import LLMProvider
from app.llm.exceptions import (
    ProviderAuthenticationError,
    ProviderBadRequestError,
    ProviderConfigurationError,
    ProviderConnectionError,
    ProviderError,
    ProviderIncompleteError,
    ProviderPermissionError,
    ProviderRateLimitError,
    ProviderRefusalError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.llm.types import (
    GenerationRequest,
    LLMResponse,
    StreamEvent,
    StreamEventType,
    TokenUsage,
    ToolCall,
)

Sleep = Callable[[float], Awaitable[None]]
logger = logging.getLogger(__name__)


class OpenAIProvider(LLMProvider):
    """只使用当前 Responses API 的异步 OpenAI Provider。"""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        client: Any | None = None,
        sleep: Sleep = asyncio.sleep,
        random_value: Callable[[], float] = random.random,
    ) -> None:
        self.settings = settings or get_settings()
        self._client = client
        self._sleep = sleep
        self._random = random_value
        self._timeout_seconds = self.settings.openai_timeout_seconds
        self._max_retries = self.settings.openai_max_retries
        # Semaphore 限制单进程同时访问上游的请求数量，防止瞬时压垮连接池或配额。
        self._semaphore = asyncio.Semaphore(self.settings.openai_max_concurrency)

    def _get_client(self) -> Any:
        """延迟创建 SDK Client，使健康检查和无 Key 启动仍然可用。"""

        if self._client is not None:
            return self._client
        if self.settings.openai_api_key is None:
            raise ProviderConfigurationError("OPENAI_API_KEY is not configured")
        self._client = AsyncOpenAI(
            api_key=self.settings.openai_api_key.get_secret_value(),
            timeout=self.settings.openai_timeout_seconds,
            max_retries=0,
        )
        return self._client

    @staticmethod
    def _request_kwargs(request: GenerationRequest, *, stream: bool = False) -> dict[str, Any]:
        """把稳定领域请求翻译成 Responses API 参数。"""

        kwargs: dict[str, Any] = {
            "model": request.model,
            "input": request.input,
            "store": False,
        }
        if stream:
            kwargs["stream"] = True
        if request.instructions is not None:
            kwargs["instructions"] = request.instructions
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            kwargs["max_output_tokens"] = request.max_output_tokens
        if request.metadata:
            kwargs["metadata"] = request.metadata
        if request.tools:
            kwargs["tools"] = list(request.tools)
        if request.tool_choice is not None:
            kwargs["tool_choice"] = request.tool_choice
        if request.parallel_tool_calls is not None:
            kwargs["parallel_tool_calls"] = request.parallel_tool_calls
        if request.text_format is not None:
            # Responses API 使用 text.format，不能混用旧式 response_format。
            kwargs["text"] = {"format": request.text_format}
        return kwargs

    async def _call_with_retry(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        """只重试明确可恢复的错误，并使用指数退避与轻量抖动。"""

        for attempt in range(self._max_retries + 1):
            try:
                async with self._semaphore:
                    async with asyncio.timeout(self._timeout_seconds):
                        return await operation()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error = self._normalize_error(exc)
                if not error.retryable or attempt >= self._max_retries:
                    raise error from exc
                # jitter 避免多个并发请求在同一时刻再次冲击上游。
                delay = min(0.5 * (2**attempt) + self._random() * 0.25, 8.0)
                logger.warning(
                    "llm_retry_scheduled",
                    extra={
                        "fields": {
                            "provider": self.__class__.__name__,
                            "error_code": error.code,
                            "attempt": attempt + 1,
                            "max_retries": self._max_retries,
                            "delay_seconds": round(delay, 3),
                        }
                    },
                )
                await self._sleep(delay)
        raise AssertionError("retry loop must return or raise")

    @staticmethod
    def _normalize_error(exc: BaseException) -> ProviderError:
        """把 OpenAI SDK/asyncio 异常归一化为稳定的 ProviderError。"""

        if isinstance(exc, ProviderError):
            return exc
        if isinstance(exc, (asyncio.TimeoutError, openai.APITimeoutError)):
            return ProviderTimeoutError("OpenAI request timed out")
        if isinstance(exc, openai.APIConnectionError):
            return ProviderConnectionError("Could not connect to OpenAI")
        if isinstance(exc, openai.AuthenticationError):
            return ProviderAuthenticationError("OpenAI authentication failed")
        if isinstance(exc, openai.PermissionDeniedError):
            return ProviderPermissionError("OpenAI permission denied")
        if isinstance(exc, openai.RateLimitError):
            return ProviderRateLimitError("OpenAI rate limit exceeded")
        if isinstance(exc, openai.BadRequestError):
            return ProviderBadRequestError("OpenAI rejected the request")
        if isinstance(exc, openai.APIStatusError):
            if exc.status_code in {408, 409, 429} or exc.status_code >= 500:
                return ProviderUnavailableError("OpenAI is temporarily unavailable")
            return ProviderResponseError("OpenAI request failed")
        return ProviderResponseError("Unexpected OpenAI provider failure")

    @staticmethod
    def _usage(response: Any) -> TokenUsage:
        """提取官方 Usage；缺失时返回零值而不是自行猜测。"""

        usage = getattr(response, "usage", None)
        if usage is None:
            return TokenUsage()
        input_tokens = int(getattr(usage, "input_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        total_tokens = int(getattr(usage, "total_tokens", input_tokens + output_tokens) or 0)
        return TokenUsage(input_tokens, output_tokens, total_tokens)

    @staticmethod
    def _tool_calls(response: Any) -> tuple[ToolCall, ...]:
        """只解析工具调用结构，真正执行留给 Phase 5 的 Tool Service。"""

        calls: list[ToolCall] = []
        for item in getattr(response, "output", ()) or ():
            if getattr(item, "type", None) == "function_call":
                calls.append(
                    ToolCall(
                        call_id=str(getattr(item, "call_id", "")),
                        name=str(getattr(item, "name", "")),
                        arguments=str(getattr(item, "arguments", "{}")),
                    )
                )
        return tuple(calls)

    @staticmethod
    def _output_items(response: Any) -> tuple[dict[str, Any], ...]:
        """把 response.output 转成可继续作为下一轮 input 的普通字典。"""

        items: list[dict[str, Any]] = []
        for item in getattr(response, "output", ()) or ():
            if isinstance(item, dict):
                items.append(item)
                continue
            dumper = getattr(item, "model_dump", None)
            if callable(dumper):
                items.append(dumper(mode="json", exclude_none=True))
                continue
            if getattr(item, "type", None) == "function_call":
                items.append(
                    {
                        "type": "function_call",
                        "call_id": str(getattr(item, "call_id", "")),
                        "name": str(getattr(item, "name", "")),
                        "arguments": str(getattr(item, "arguments", "{}")),
                    }
                )
        return tuple(items)

    @classmethod
    def _parse_response(cls, response: Any) -> LLMResponse:
        """校验 Responses 状态并转换为 Provider 无关响应。"""

        status = str(getattr(response, "status", "completed"))
        if status == "failed":
            raise ProviderResponseError("OpenAI response failed")
        if status == "incomplete":
            reason = getattr(getattr(response, "incomplete_details", None), "reason", "unknown")
            raise ProviderIncompleteError(f"OpenAI response is incomplete: {reason}")

        text = str(getattr(response, "output_text", "") or "")
        tool_calls = cls._tool_calls(response)
        refusals = [
            getattr(content, "refusal", None)
            for item in getattr(response, "output", ()) or ()
            for content in getattr(item, "content", ()) or ()
            if getattr(content, "type", None) == "refusal"
        ]
        if not text and refusals and not tool_calls:
            raise ProviderRefusalError("OpenAI refused to produce the requested output")

        return LLMResponse(
            text=text,
            model=str(getattr(response, "model", "")),
            provider_response_id=str(getattr(response, "id", "")),
            provider_request_id=getattr(response, "_request_id", None),
            usage=cls._usage(response),
            status=status,
            tool_calls=tool_calls,
            output_items=cls._output_items(response),
        )

    async def generate(self, request: GenerationRequest) -> LLMResponse:
        """执行非流式 Responses API 调用。"""

        client = self._get_client()
        response = await self._call_with_retry(
            lambda: client.responses.create(**self._request_kwargs(request))
        )
        return self._parse_response(response)

    async def stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
        """把 SDK 细粒度事件映射为统一事件，并保证最终关闭上游流。"""

        client = self._get_client()
        stream = await self._call_with_retry(
            lambda: client.responses.create(**self._request_kwargs(request, stream=True))
        )
        try:
            async for event in stream:
                event_type = getattr(event, "type", "")
                if event_type == "response.created":
                    response = getattr(event, "response", None)
                    yield StreamEvent(
                        StreamEventType.START,
                        response_id=getattr(response, "id", None),
                    )
                elif event_type == "response.output_text.delta":
                    yield StreamEvent(StreamEventType.TEXT_DELTA, delta=str(event.delta))
                elif event_type == "response.completed":
                    response = self._parse_response(event.response)
                    yield StreamEvent(
                        StreamEventType.COMPLETED,
                        response_id=response.provider_response_id,
                        response=response,
                    )
                elif event_type == "response.failed":
                    raise ProviderResponseError("OpenAI streamed response failed")
                elif event_type == "response.incomplete":
                    raise ProviderIncompleteError("OpenAI streamed response is incomplete")
                elif event_type == "error":
                    raise ProviderResponseError("OpenAI streaming error")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise self._normalize_error(exc) from exc
        finally:
            # 正常完成、异常和客户端取消都必须走这里释放 HTTP 流资源。
            closer = getattr(stream, "close", None) or getattr(stream, "aclose", None)
            if closer is not None:
                result = closer()
                if inspect.isawaitable(result):
                    await result
