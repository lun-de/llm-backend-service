"""按明确配置选择 Reranker；禁止用 Mock 冒充线上服务。"""

from app.core.config import Settings
from app.rag.rerank.base import BaseReranker
from app.rag.rerank.noop import NoOpReranker


def build_reranker(settings: Settings) -> BaseReranker:
    if settings.rag_rerank_provider == "none":
        return NoOpReranker()
    raise ValueError(f"Unsupported Rerank provider: {settings.rag_rerank_provider}")
