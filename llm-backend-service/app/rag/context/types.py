"""Context Builder 和后续 RAG Service 之间的结构化契约。"""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class RAGSource:
    source_id: str
    document_id: UUID
    filename: str
    file_type: str
    chunk_id: UUID
    chunk_index: int
    page_number: int | None
    section: str | None
    content_excerpt: str
    retrieval_score: float
    rerank_score: float | None
    original_rank: int
    reranked_rank: int


@dataclass(frozen=True, slots=True)
class RAGContext:
    text: str
    sources: list[RAGSource]
    estimated_tokens: int
    omitted_count: int
    duplicate_count: int


@dataclass(frozen=True, slots=True)
class RAGPrompt:
    system_prompt: str
    user_prompt: str
    context: RAGContext
    estimated_input_tokens: int
    output_token_reserve: int
    total_token_budget: int
