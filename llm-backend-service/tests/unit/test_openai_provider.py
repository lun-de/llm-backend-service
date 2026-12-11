import asyncio
from types import SimpleNamespace

import httpx
import openai
import pytest

from app.core.config import Settings
from app.llm.exceptions import (
    ProviderBadRequestError,
    ProviderConfigurationError,
    ProviderIncompleteError,
    ProviderRateLimitError,
    ProviderRefusalError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.llm.openai_provider import OpenAIProvider
from app.llm.types import GenerationRequest, StreamEventType


def settings(**overrides) -> Settings:
    return Settings(
        openai_api_key="test-key",
        openai_max_retries=2,
        openai_timeout_seconds=1,
        _env_file=None,
        **overrides,
    )


def response(**overrides):
    values = {
        "id": "resp_123",
        "_request_id": "req_123",
        "model": "test-model",
        "status": "completed",
        "output_text": "hello",
        "output": [],
        "usage": SimpleNamespace(input_tokens=3, output_tokens=2, total_tokens=5),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeResponses:
    def __init__(self, values):
        self.values = list(values)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        value = self.values.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value


class FakeClient:
    def __init__(self, values):
        self.responses = FakeResponses(values)


class FakeStream:
    def __init__(self, events):
        self.events = list(events)
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.events:
            raise StopAsyncIteration
        value = self.events.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_generate_maps_response_usage_and_tool_calls() -> None:
    function_call = SimpleNamespace(
        type="function_call", call_id="call_1", name="lookup", arguments='{"id":1}'
    )
    client = FakeClient([response(output=[function_call])])
    provider = OpenAIProvider(settings=settings(), client=client)

    result = await provider.generate(
        GenerationRequest(
            model="test-model",
            input=[{"role": "user", "content": "hi"}],
            instructions="be concise",
            temperature=0.2,
            max_output_tokens=100,
            metadata={"request_id": "local"},
        )
    )

    assert result.text == "hello"
    assert result.usage.total_tokens == 5
    assert result.tool_calls[0].call_id == "call_1"
    assert client.responses.calls[0] == {
        "model": "test-model",
        "input": [{"role": "user", "content": "hi"}],
        "store": False,
        "instructions": "be concise",
        "temperature": 0.2,
        "max_output_tokens": 100,
        "metadata": {"request_id": "local"},
    }


@pytest.mark.asyncio
async def test_generate_retries_only_retryable_errors() -> None:
    delays = []

    async def sleep(delay: float) -> None:
        delays.append(delay)

    client = FakeClient([ProviderUnavailableError("temporary"), response()])
    provider = OpenAIProvider(
        settings=settings(), client=client, sleep=sleep, random_value=lambda: 0
    )
    result = await provider.generate(GenerationRequest(model="test-model", input="hi"))
    assert result.text == "hello"
    assert delays == [0.5]
    assert len(client.responses.calls) == 2

    client = FakeClient([ProviderBadRequestError("bad")])
    provider = OpenAIProvider(settings=settings(), client=client, sleep=sleep)
    with pytest.raises(ProviderBadRequestError):
        await provider.generate(GenerationRequest(model="test-model", input="hi"))
    assert len(client.responses.calls) == 1


@pytest.mark.asyncio
async def test_missing_api_key_fails_at_call_time() -> None:
    provider = OpenAIProvider(settings=Settings(openai_api_key=None, _env_file=None))
    with pytest.raises(ProviderConfigurationError):
        await provider.generate(GenerationRequest(model="test-model", input="hi"))


@pytest.mark.asyncio
async def test_incomplete_and_refusal_are_distinct_errors() -> None:
    incomplete = response(
        status="incomplete", incomplete_details=SimpleNamespace(reason="max_output_tokens")
    )
    provider = OpenAIProvider(settings=settings(), client=FakeClient([incomplete]))
    with pytest.raises(ProviderIncompleteError, match="max_output_tokens"):
        await provider.generate(GenerationRequest(model="test-model", input="hi"))

    refusal_content = SimpleNamespace(type="refusal", refusal="not allowed")
    refusal = response(output_text="", output=[SimpleNamespace(content=[refusal_content])])
    provider = OpenAIProvider(settings=settings(), client=FakeClient([refusal]))
    with pytest.raises(ProviderRefusalError):
        await provider.generate(GenerationRequest(model="test-model", input="hi"))


@pytest.mark.asyncio
async def test_stream_maps_semantic_events_and_closes_resource() -> None:
    completed = response(output_text="hello")
    stream = FakeStream(
        [
            SimpleNamespace(
                type="response.created", response=SimpleNamespace(id="resp_123")
            ),
            SimpleNamespace(type="response.output_text.delta", delta="hel"),
            SimpleNamespace(type="response.output_text.delta", delta="lo"),
            SimpleNamespace(type="response.completed", response=completed),
        ]
    )
    client = FakeClient([stream])
    provider = OpenAIProvider(settings=settings(), client=client)

    events = [
        event
        async for event in provider.stream(
            GenerationRequest(model="test-model", input="hi")
        )
    ]

    assert [event.type for event in events] == [
        StreamEventType.START,
        StreamEventType.TEXT_DELTA,
        StreamEventType.TEXT_DELTA,
        StreamEventType.COMPLETED,
    ]
    assert "".join(event.delta or "" for event in events) == "hello"
    assert events[-1].response.usage.total_tokens == 5
    assert stream.closed is True
    assert client.responses.calls[0]["stream"] is True


@pytest.mark.asyncio
async def test_stream_failure_is_normalized_and_resource_is_closed() -> None:
    stream = FakeStream([SimpleNamespace(type="response.failed")])
    provider = OpenAIProvider(settings=settings(), client=FakeClient([stream]))
    with pytest.raises(Exception, match="streamed response failed"):
        async for _ in provider.stream(GenerationRequest(model="test-model", input="hi")):
            pass
    assert stream.closed is True


@pytest.mark.asyncio
async def test_stream_cancellation_propagates_and_closes_resource() -> None:
    stream = FakeStream([asyncio.CancelledError()])
    provider = OpenAIProvider(settings=settings(), client=FakeClient([stream]))
    with pytest.raises(asyncio.CancelledError):
        async for _ in provider.stream(GenerationRequest(model="test-model", input="hi")):
            pass
    assert stream.closed is True


def test_sdk_errors_are_normalized_without_leaking_upstream_messages() -> None:
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    response_429 = httpx.Response(429, request=request)
    rate_limit = OpenAIProvider._normalize_error(
        openai.RateLimitError("upstream secret", response=response_429, body=None)
    )
    assert isinstance(rate_limit, ProviderRateLimitError)
    assert rate_limit.retryable
    assert isinstance(
        OpenAIProvider._normalize_error(openai.APITimeoutError(request=request)),
        ProviderTimeoutError,
    )
    unexpected = OpenAIProvider._normalize_error(ValueError("internal secret"))
    assert isinstance(unexpected, ProviderResponseError)
    assert "secret" not in str(unexpected)


def test_request_kwargs_places_structured_schema_under_text_format() -> None:
    format_config = {
        "type": "json_schema",
        "name": "order_analysis",
        "schema": {"type": "object", "additionalProperties": False},
        "strict": True,
    }

    kwargs = OpenAIProvider._request_kwargs(
        GenerationRequest(
            model="test-model",
            input="analyze",
            text_format=format_config,
        )
    )

    assert kwargs["text"] == {"format": format_config}
    assert "response_format" not in kwargs
