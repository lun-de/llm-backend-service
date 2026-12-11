from collections.abc import AsyncIterator

import pytest

from app.llm.base import LLMProvider
from app.llm.exceptions import ProviderUnavailableError
from app.llm.model_router import ModelRouter
from app.llm.types import GenerationRequest, LLMResponse, StreamEvent, TokenUsage


def llm_response(model: str) -> LLMResponse:
    return LLMResponse("ok", model, "resp", "req", TokenUsage())


class FakeProvider(LLMProvider):
    def __init__(self, results):
        self.results = list(results)
        self.models = []

    async def generate(self, request: GenerationRequest) -> LLMResponse:
        self.models.append(request.model)
        result = self.results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result

    async def stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
        self.models.append(request.model)
        if False:
            yield StreamEvent  # pragma: no cover


@pytest.mark.asyncio
async def test_router_selects_scenario_and_explicit_model() -> None:
    provider = FakeProvider([llm_response("analysis-model"), llm_response("explicit")])
    router = ModelRouter(
        provider, default_model="default", routes={"analysis": "analysis-model"}
    )
    request = GenerationRequest(model="ignored", input="hi")
    await router.generate(request, scenario="analysis")
    await router.generate(request, requested_model="explicit")
    assert provider.models == ["analysis-model", "explicit"]


@pytest.mark.asyncio
async def test_router_falls_back_only_for_retryable_implicit_route() -> None:
    provider = FakeProvider(
        [ProviderUnavailableError("temporary"), llm_response("fallback")]
    )
    router = ModelRouter(provider, default_model="primary", fallback_model="fallback")
    result = await router.generate(GenerationRequest(model="ignored", input="hi"))
    assert result.model == "fallback"
    assert provider.models == ["primary", "fallback"]

    provider = FakeProvider([ProviderUnavailableError("temporary")])
    router = ModelRouter(provider, default_model="primary", fallback_model="fallback")
    with pytest.raises(ProviderUnavailableError):
        await router.generate(
            GenerationRequest(model="ignored", input="hi"), requested_model="explicit"
        )
    assert provider.models == ["explicit"]

