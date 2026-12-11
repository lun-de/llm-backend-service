"""检索层内部稳定结果类型。"""

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    chunk_id: UUID
    document_id: UUID
    knowledge_base_id: UUID
    filename: str
    file_type: str
    chunk_index: int
    content: str
    token_count: int
    metadata: dict[str, Any]
    retrieval_score: float
    original_rank: int = 0
    reranked_rank: int = 0
    rerank_score: float | None = None


@dataclass(frozen=True, slots=True)
class RetrievalSearchResult:
    results: list[RetrievalResult]
    query_model: str
    embedding_ms: float
    vector_search_ms: float
    rerank_ms: float
    retrieval_ms: float
    rerank_applied: bool = False
    rerank_status: str = "skipped"
    rerank_provider: str = "none"
    rerank_model: str | None = None
    applied_filters: dict[str, Any] = field(default_factory=dict)
