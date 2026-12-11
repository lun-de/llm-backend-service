"""Phase 9.5 检索 API 请求和响应契约。"""

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RetrievalMetadataFilter(BaseModel):
    """仅允许公开字段，extra=forbid 防止任意 JSONPath/SQL 条件注入。"""

    model_config = ConfigDict(extra="forbid")

    file_type: Literal["pdf", "markdown", "txt"] | None = None
    page_number: int | None = Field(default=None, ge=1)
    section: str | None = Field(default=None, min_length=1, max_length=500)

    @field_validator("section")
    @classmethod
    def normalize_section(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("section cannot be blank")
        return normalized


class RetrievalSearchRequest(BaseModel):
    """检索请求。

    ``top_k`` 是最终最多返回数量，不是 pgvector 的内部候选数量；内部还会乘
    oversample factor。Schema 上限是 100，部署层会再用 max_top_k 做更严格限制。
    """

    model_config = ConfigDict(extra="forbid")

    knowledge_base_id: UUID
    query: str = Field(min_length=1, max_length=10_000)
    top_k: int | None = Field(default=None, ge=1, le=100)
    similarity_threshold: float | None = Field(default=None, ge=-1.0, le=1.0)
    document_ids: list[UUID] = Field(default_factory=list, max_length=100)
    metadata_filter: RetrievalMetadataFilter = Field(
        default_factory=RetrievalMetadataFilter
    )

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("query cannot be blank")
        return normalized

    @field_validator("document_ids")
    @classmethod
    def unique_document_ids(cls, value: list[UUID]) -> list[UUID]:
        return list(dict.fromkeys(value))


class RetrievalItem(BaseModel):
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
    original_rank: int
    reranked_rank: int
    rerank_score: float | None


class RetrievalSearchResponse(BaseModel):
    results: list[RetrievalItem]
    query_model: str
    embedding_ms: float
    vector_search_ms: float
    rerank_ms: float
    retrieval_ms: float
    rerank_applied: bool
    rerank_status: Literal["skipped", "applied"]
    rerank_provider: str
    rerank_model: str | None
    applied_filters: dict[str, Any]
