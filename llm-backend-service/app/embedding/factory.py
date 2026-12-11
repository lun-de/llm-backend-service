"""Embedding Provider/Service 的进程级装配工厂。"""

from functools import lru_cache

from app.core.config import get_settings
from app.embedding.base import BaseEmbeddingProvider
from app.embedding.local_qwen_provider import LocalQwenEmbeddingProvider
from app.embedding.service import EmbeddingService


@lru_cache
def get_embedding_provider() -> BaseEmbeddingProvider:
    settings = get_settings()
    if settings.rag_embedding_provider != "local_qwen":
        raise ValueError(f"Unsupported embedding provider: {settings.rag_embedding_provider}")
    return LocalQwenEmbeddingProvider(settings=settings)


@lru_cache
def get_embedding_service() -> EmbeddingService:
    settings = get_settings()
    return EmbeddingService(
        get_embedding_provider(),
        batch_size=settings.rag_embedding_batch_size,
        dimension=settings.rag_embedding_dimension,
    )


def build_embedding_service(settings) -> EmbeddingService:
    """为应用工厂注入的 Settings 创建隔离实例，便于测试和多应用共存。"""

    return EmbeddingService(
        LocalQwenEmbeddingProvider(settings=settings),
        batch_size=settings.rag_embedding_batch_size,
        dimension=settings.rag_embedding_dimension,
    )
