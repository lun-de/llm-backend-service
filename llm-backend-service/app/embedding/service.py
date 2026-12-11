"""Embedding 分批编排和跨批次完整性校验。"""

import math

from app.embedding.base import BaseEmbeddingProvider
from app.embedding.exceptions import EmbeddingBadRequestError, EmbeddingResponseError
from app.embedding.types import EmbeddingResponse


class EmbeddingService:
    def __init__(self, provider: BaseEmbeddingProvider, *, batch_size: int, dimension: int) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self.provider = provider
        self.batch_size = batch_size
        self.dimension = dimension

    async def embed_texts(self, texts: list[str]) -> EmbeddingResponse:
        if not texts:
            raise EmbeddingBadRequestError("Embedding input cannot be empty")
        vectors: list[list[float]] = []
        usage_tokens = 0
        model = ""
        for start in range(0, len(texts), self.batch_size):
            result = await self.provider.embed_batch(texts[start : start + self.batch_size])
            model = result.model
            usage_tokens += result.usage_tokens
            vectors.extend(result.vectors)
        if len(vectors) != len(texts):
            raise EmbeddingResponseError("Embedding response count does not match input count")
        for vector in vectors:
            if len(vector) != self.dimension:
                raise EmbeddingResponseError(f"Embedding dimension must be {self.dimension}")
            if any(not math.isfinite(float(value)) for value in vector):
                raise EmbeddingResponseError("Embedding contains NaN or infinity")
        return EmbeddingResponse(vectors, model, self.dimension, usage_tokens)
