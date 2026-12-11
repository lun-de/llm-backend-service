"""Reranker 输入输出之间的稳定领域类型。"""

from dataclasses import dataclass

from app.rag.retrieval.types import RetrievalResult


@dataclass(frozen=True, slots=True)
class RerankItem:
    """保留向量召回顺序和重排后顺序，便于评估与排障。"""

    candidate: RetrievalResult
    original_rank: int
    reranked_rank: int
    rerank_score: float | None


@dataclass(frozen=True, slots=True)
class RerankResult:
    items: list[RerankItem]
    applied: bool
    provider: str
    model: str | None = None
