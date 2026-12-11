from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.llm.local_qwen_provider import LocalQwenProvider
from app.llm.types import GenerationRequest, StreamEventType


class FakeResponses:
    def __init__(self, values):
        self.values = list(values)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.values.pop(0)


class FakeClient:
    def __init__(self, values):
        self.responses = FakeResponses(values)


class FakeStream:
    def __init__(self, events):
        self.events = iter(events)
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self.events)
        except StopIteration as exc:
            raise StopAsyncIteration from exc

    async def close(self):
        self.closed = True


def completed(text: str = "你好"):
    return SimpleNamespace(
        id="ollama-response",
        model="qwen3:8b",
        status="completed",
        output_text=text,
        output=[],
        usage=SimpleNamespace(input_tokens=5, output_tokens=2, total_tokens=7),
    )


def qwen_settings() -> Settings:
    return Settings(
        llm_provider="local_qwen",
        local_qwen_base_url="http://127.0.0.1:11434/v1/",
        local_qwen_model="qwen3:8b",
        local_qwen_reasoning_effort="none",
        _env_file=None,
    )


@pytest.mark.asyncio
async def test_local_qwen_generate_uses_responses_and_disables_thinking() -> None:
    client = FakeClient([completed()])
    provider = LocalQwenProvider(settings=qwen_settings(), client=client)

    result = await provider.generate(GenerationRequest(model="qwen3:8b", input="你好"))

    assert result.text == "你好"
    assert result.model == "qwen3:8b"
    assert client.responses.calls[0]["reasoning"] == {"effort": "none"}
    assert client.responses.calls[0]["store"] is False


@pytest.mark.asyncio
async def test_local_qwen_stream_reuses_openai_compatible_event_protocol() -> None:
    final = completed()
    stream = FakeStream(
        [
            SimpleNamespace(type="response.created", response=SimpleNamespace(id="r1")),
            SimpleNamespace(type="response.output_text.delta", delta="你"),
            SimpleNamespace(type="response.output_text.delta", delta="好"),
            SimpleNamespace(type="response.completed", response=final),
        ]
    )
    client = FakeClient([stream])
    provider = LocalQwenProvider(settings=qwen_settings(), client=client)

    events = [
        event
        async for event in provider.stream(
            GenerationRequest(model="qwen3:8b", input="你好")
        )
    ]

    assert [event.type for event in events] == [
        StreamEventType.START,
        StreamEventType.TEXT_DELTA,
        StreamEventType.TEXT_DELTA,
        StreamEventType.COMPLETED,
    ]
    assert stream.closed is True
    assert client.responses.calls[0]["stream"] is True


def test_local_qwen_builds_client_with_ollama_url_and_dummy_key(monkeypatch) -> None:
    captured = {}

    def fake_client(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("app.llm.local_qwen_provider.AsyncOpenAI", fake_client)
    provider = LocalQwenProvider(settings=qwen_settings())

    provider._get_client()

    assert captured["base_url"] == "http://127.0.0.1:11434/v1"
    assert captured["api_key"] == "ollama"
