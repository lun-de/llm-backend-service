import asyncio
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.embedding.base import BaseEmbeddingProvider
from app.embedding.exceptions import (
    EmbeddingBadRequestError,
    EmbeddingResponseError,
    EmbeddingUnavailableError,
)
from app.embedding.local_qwen_provider import LocalQwenEmbeddingProvider
from app.embedding.service import EmbeddingService
from app.embedding.types import EmbeddingResponse


class FakeEmbeddings:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        value = self.responses.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value


def response(vectors: list[list[float]]):
    return SimpleNamespace(
        data=[SimpleNamespace(index=index, embedding=vector) for index, vector in enumerate(vectors)],
        model="qwen3-embedding:0.6b",
        usage=SimpleNamespace(total_tokens=7),
    )


def provider(responses, **settings_overrides):
    settings = Settings(
        app_env="test",
        rag_embedding_max_retries=0,
        rag_embedding_batch_size=2,
        _env_file=None,
        **settings_overrides,
    )
    embeddings = FakeEmbeddings(responses)
    client = SimpleNamespace(embeddings=embeddings)
    return LocalQwenEmbeddingProvider(settings=settings, client=client), embeddings


async def test_local_qwen_single_and_batch_send_real_512_dimension() -> None:
    item, embeddings = provider([response([[0.1] * 512, [0.2] * 512])])
    result = await item.embed_batch(["a", "b"])
    assert len(result.vectors) == 2
    assert result.dimension == 512
    assert embeddings.calls[0]["dimensions"] == 512
    assert embeddings.calls[0]["model"] == "qwen3-embedding:0.6b"


async def test_local_qwen_rejects_empty_and_oversized_input() -> None:
    item, _ = provider([])
    with pytest.raises(EmbeddingBadRequestError):
        await item.embed_batch([])
    with pytest.raises(EmbeddingBadRequestError):
        await item.embed_batch(["a", "b", "c"])


@pytest.mark.parametrize(
    "vectors",
    [
        [[0.1] * 512],
        [[0.1] * 511, [0.2] * 512],
        [[float("nan")] + [0.1] * 511, [0.2] * 512],
        [[float("inf")] + [0.1] * 511, [0.2] * 512],
    ],
)
async def test_local_qwen_rejects_invalid_response(vectors) -> None:
    item, _ = provider([response(vectors)])
    with pytest.raises(EmbeddingResponseError):
        await item.embed_batch(["a", "b"])


async def test_local_qwen_retries_transient_failure() -> None:
    sleeps = []
    settings = Settings(
        app_env="test", rag_embedding_max_retries=1, rag_embedding_batch_size=2, _env_file=None
    )
    embeddings = FakeEmbeddings(
        [EmbeddingUnavailableError("busy"), response([[0.1] * 512])]
    )

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    item = LocalQwenEmbeddingProvider(
        settings=settings,
        client=SimpleNamespace(embeddings=embeddings),
        sleep=sleep,
        random_value=lambda: 0,
    )
    result = await item.embed("hello")
    assert len(result.vectors[0]) == 512
    assert len(embeddings.calls) == 2
    assert sleeps == [0.5]


class RecordingProvider(BaseEmbeddingProvider):
    def __init__(self) -> None:
        self.batches = []

    async def embed(self, text: str) -> EmbeddingResponse:
        return await self.embed_batch([text])

    async def embed_batch(self, texts: list[str]) -> EmbeddingResponse:
        self.batches.append(list(texts))
        return EmbeddingResponse([[0.0] * 512 for _ in texts], "stub", 512, len(texts))


async def test_embedding_service_splits_batches_and_preserves_order() -> None:
    item = RecordingProvider()
    result = await EmbeddingService(item, batch_size=2, dimension=512).embed_texts(
        ["a", "b", "c", "d", "e"]
    )
    assert item.batches == [["a", "b"], ["c", "d"], ["e"]]
    assert len(result.vectors) == 5
    assert result.usage_tokens == 5
