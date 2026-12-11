"""基础模型路由：支持默认模型、场景模型和安全的失败降级。"""

from collections.abc import AsyncIterator
from dataclasses import replace

from app.llm.base import LLMProvider
from app.llm.exceptions import ProviderError
from app.llm.types import GenerationRequest, LLMResponse, StreamEvent


class ModelRouter:
    """在不让业务服务了解 Provider 细节的前提下选择模型。"""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        default_model: str,
        routes: dict[str, str] | None = None,
        fallback_model: str | None = None,
    ) -> None:
        self.provider = provider
        self.default_model = default_model
        self.routes = routes or {}
        self.fallback_model = fallback_model

    def select_model(self, *, scenario: str = "default", requested_model: str | None = None) -> str:
        """显式指定模型优先，其次使用场景路由，最后回到默认模型。"""

        return requested_model or self.routes.get(scenario, self.default_model)

    async def generate(
        self,
        request: GenerationRequest,
        *,
        scenario: str = "default",
        requested_model: str | None = None,
    ) -> LLMResponse:
        model = self.select_model(scenario=scenario, requested_model=requested_model)
        routed = replace(request, model=model)
        try:
            return await self.provider.generate(routed)
        except ProviderError as exc:
            # 只有可重试错误、未显式指定模型时才允许静默降级。
            if (
                not exc.retryable
                or self.fallback_model is None
                or self.fallback_model == model
                or requested_model is not None
            ):
                raise
            return await self.provider.generate(replace(request, model=self.fallback_model))

    def stream(
        self,
        request: GenerationRequest,
        *,
        scenario: str = "default",
        requested_model: str | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """流式请求只做模型选择，不在产生增量后自动重放或降级。"""

        model = self.select_model(scenario=scenario, requested_model=requested_model)
        return self.provider.stream(replace(request, model=model))
