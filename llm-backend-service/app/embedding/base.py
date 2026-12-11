"""Embedding Provider 抽象契约。"""

from abc import ABC, abstractmethod

from app.embedding.types import EmbeddingResponse


class BaseEmbeddingProvider(ABC):
    """所有 Embedding 实现必须支持单条和批量输入。"""

    @abstractmethod
    async def embed(self, text: str) -> EmbeddingResponse:
        raise NotImplementedError

    @abstractmethod
    async def embed_batch(self, texts: list[str]) -> EmbeddingResponse:
        raise NotImplementedError
