"""通过 Ollama OpenAI-compatible Embeddings API 调用本地 Qwen。"""

import asyncio
import math
import random
from collections.abc import Awaitable, Callable
from typing import Any

import openai
from openai import AsyncOpenAI

from app.core.config import Settings, get_settings
from app.embedding.base import BaseEmbeddingProvider
from app.embedding.exceptions import (
    EmbeddingBadRequestError,
    EmbeddingConnectionError,
    EmbeddingError,
    EmbeddingRateLimitError,
    EmbeddingResponseError,
    EmbeddingTimeoutError,
    EmbeddingUnavailableError,
)
from app.embedding.types import EmbeddingResponse

Sleep = Callable[[float], Awaitable[None]]


class LocalQwenEmbeddingProvider(BaseEmbeddingProvider):
    """请求模型原生输出 512 维向量；绝不在应用侧截断。"""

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
        self._semaphore = asyncio.Semaphore(self.settings.rag_embedding_max_concurrency)

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = AsyncOpenAI(
                base_url=self.settings.rag_embedding_base_url.rstrip("/"),
                api_key=self.settings.rag_embedding_api_key.get_secret_value(),
                timeout=self.settings.rag_embedding_timeout_seconds,
                max_retries=0,
            )
        return self._client

    async def embed(self, text: str) -> EmbeddingResponse:
        return await self.embed_batch([text])

    async def embed_batch(self, texts: list[str]) -> EmbeddingResponse:
        if not texts or any(not isinstance(text, str) or not text.strip() for text in texts):
            raise EmbeddingBadRequestError("Embedding input must contain non-blank text")
        if len(texts) > self.settings.rag_embedding_batch_size:
            raise EmbeddingBadRequestError("Embedding batch exceeds configured batch size")

        async def operation() -> Any:
            return await self._get_client().embeddings.create(
                model=self.settings.rag_embedding_model,
                input=texts,
                dimensions=self.settings.rag_embedding_dimension,
                encoding_format="float",
            )

        response = await self._call_with_retry(operation)
        data = sorted(list(getattr(response, "data", ()) or ()), key=lambda item: item.index)
        vectors = [list(item.embedding) for item in data]
        self._validate_vectors(vectors, expected_count=len(texts))
        usage = getattr(response, "usage", None)
        usage_tokens = int(getattr(usage, "total_tokens", 0) or 0)
        return EmbeddingResponse(
            vectors=vectors,
            model=str(getattr(response, "model", self.settings.rag_embedding_model)),
            dimension=self.settings.rag_embedding_dimension,
            usage_tokens=usage_tokens,
        )

    def _validate_vectors(self, vectors: list[list[float]], *, expected_count: int) -> None:
        if len(vectors) != expected_count:
            raise EmbeddingResponseError("Embedding response count does not match input count")
        expected_dimension = self.settings.rag_embedding_dimension
        for vector in vectors:
            if len(vector) != expected_dimension:
                raise EmbeddingResponseError(
                    f"Embedding dimension must be {expected_dimension}, got {len(vector)}"
                )
            if any(not math.isfinite(float(value)) for value in vector):
                raise EmbeddingResponseError("Embedding contains NaN or infinity")

    async def _call_with_retry(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        for attempt in range(self.settings.rag_embedding_max_retries + 1):
            try:
                async with self._semaphore:
                    async with asyncio.timeout(self.settings.rag_embedding_timeout_seconds):
                        return await operation()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error = self._normalize_error(exc)
                if not error.retryable or attempt >= self.settings.rag_embedding_max_retries:
                    raise error from exc
                delay = min(0.5 * (2**attempt) + self._random() * 0.25, 8.0)
                await self._sleep(delay)
        raise AssertionError("retry loop must return or raise")

    @staticmethod
    def _normalize_error(exc: BaseException) -> EmbeddingError:
        if isinstance(exc, EmbeddingError):
            return exc
        if isinstance(exc, (asyncio.TimeoutError, openai.APITimeoutError)):
            return EmbeddingTimeoutError("Embedding request timed out")
        if isinstance(exc, openai.APIConnectionError):
            return EmbeddingConnectionError("Could not connect to embedding service")
        if isinstance(exc, openai.RateLimitError):
            return EmbeddingRateLimitError("Embedding service rate limit exceeded")
        if isinstance(exc, openai.BadRequestError):
            return EmbeddingBadRequestError("Embedding service rejected the request")
        if isinstance(exc, openai.APIStatusError) and exc.status_code >= 500:
            return EmbeddingUnavailableError("Embedding service is temporarily unavailable")
        return EmbeddingResponseError("Unexpected embedding provider failure")
