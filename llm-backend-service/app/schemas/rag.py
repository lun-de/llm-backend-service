"""无状态 RAG 普通与流式问答共用的 API 契约。"""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.chat import UsageView
from app.schemas.retrieval import RetrievalMetadataFilter


class RAGChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_base_id: UUID
    question: str = Field(min_length=1, max_length=10_000)
    top_k: int | None = Field(default=None, ge=1, le=100)
    similarity_threshold: float | None = Field(default=None, ge=-1.0, le=1.0)
    document_ids: list[UUID] = Field(default_factory=list, max_length=100)
    metadata_filter: RetrievalMetadataFilter = Field(
        default_factory=RetrievalMetadataFilter
    )
    model: str | None = Field(default=None, min_length=1, max_length=128)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_output_tokens: int | None = Field(default=None, ge=1, le=100_000)

    @field_validator("question")
    @classmethod
    def normalize_question(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("question cannot be blank")
        return normalized

    @field_validator("document_ids")
    @classmethod
    def unique_document_ids(cls, value: list[UUID]) -> list[UUID]:
        return list(dict.fromkeys(value))


class RAGAutoChatRequest(BaseModel):
    """跨当前用户全部知识库的无状态自然语言问答请求。"""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=10_000)
    top_k: int | None = Field(default=None, ge=1, le=100)
    similarity_threshold: float | None = Field(default=None, ge=-1.0, le=1.0)
    model: str | None = Field(default=None, min_length=1, max_length=128)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_output_tokens: int | None = Field(default=None, ge=1, le=100_000)

    @field_validator("question")
    @classmethod
    def normalize_question(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("question cannot be blank")
        return normalized


class RAGSourceView(BaseModel):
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


class RAGTimingView(BaseModel):
    embedding_ms: float
    vector_search_ms: float
    rerank_ms: float
    retrieval_ms: float
    context_ms: float
    generation_ms: float
    total_ms: float


class RAGChatResponse(BaseModel):
    answer: str
    model: str | None
    sources: list[RAGSourceView]
    usage: UsageView
    timing: RAGTimingView
    grounded: bool
    query_model: str
    rerank_applied: bool
    rerank_status: Literal["skipped", "applied"]
    rerank_provider: str
    invalid_citation_count: int = 0
