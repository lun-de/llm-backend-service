"""通过 Ollama OpenAI-compatible Responses API 接入本地 Qwen。"""

import asyncio
import random
from collections.abc import Callable
from typing import Any

from openai import AsyncOpenAI

from app.core.config import Settings, get_settings
from app.llm.openai_provider import OpenAIProvider, Sleep
from app.llm.types import GenerationRequest


class LocalQwenProvider(OpenAIProvider):
    """复用 Responses 协议转换，但把 SDK Client 指向本机 Ollama。"""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        client: Any | None = None,
        sleep: Sleep = asyncio.sleep,
        random_value: Callable[[], float] = random.random,
    ) -> None:
        super().__init__(
            settings=settings or get_settings(),
            client=client,
            sleep=sleep,
            random_value=random_value,
        )
        self._timeout_seconds = self.settings.local_qwen_timeout_seconds
        self._max_retries = self.settings.local_qwen_max_retries
        self._semaphore = asyncio.Semaphore(self.settings.local_qwen_max_concurrency)

    def _get_client(self) -> Any:
        """延迟创建指向 Ollama `/v1` 的 AsyncOpenAI 客户端。"""

        if self._client is None:
            self._client = AsyncOpenAI(
                base_url=self.settings.local_qwen_base_url.rstrip("/"),
                api_key=self.settings.local_qwen_api_key.get_secret_value(),
                timeout=self._timeout_seconds,
                max_retries=0,
            )
        return self._client

    def _request_kwargs(
        self, request: GenerationRequest, *, stream: bool = False
    ) -> dict[str, Any]:
        """为 Qwen3 显式设置 reasoning effort，默认关闭 thinking 保证输出预算可控。"""

        kwargs = super()._request_kwargs(request, stream=stream)
        kwargs["reasoning"] = {"effort": self.settings.local_qwen_reasoning_effort}
        return kwargs
