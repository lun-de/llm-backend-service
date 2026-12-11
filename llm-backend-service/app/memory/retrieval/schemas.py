"""Memory Retrieval 查询、候选和返回结构。"""

from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.memory.core import MemoryScope, MemorySourceReference, MemoryType


class MemoryRetrievalMode(StrEnum):
    """关键词、向量或两者融合三种显式检索模式。"""

    KEYWORD = "keyword"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"


class MemoryRetrievalQuery(BaseModel):
    """内部检索命令；user_id 必须来自可信认证或 Agent 上下文。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    tenant_id: str = Field(default="dev-tenant", min_length=1, max_length=128)
    request_id: str = Field(
        default_factory=lambda: str(uuid4()), min_length=1, max_length=128
    )
    query: str = Field(min_length=1, max_length=2_000)
    conversation_id: UUID | None = None
    scopes: tuple[MemoryScope, ...] = (MemoryScope.USER,)
    mode: MemoryRetrievalMode = MemoryRetrievalMode.HYBRID
    top_k: int | None = Field(default=None, ge=1, le=100)
    minimum_relevance: float | None = Field(default=None, ge=0, le=1)

    @field_validator("user_id", "query")
    @classmethod
    def normalize_required_text(cls, value: str, info) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError(f"{info.field_name} cannot be blank")
        return normalized

    @field_validator("scopes")
    @classmethod
    def unique_scopes(
        cls, value: tuple[MemoryScope, ...]
    ) -> tuple[MemoryScope, ...]:
        if not value:
            raise ValueError("at least one memory scope is required")
        return tuple(dict.fromkeys(value))

    @model_validator(mode="after")
    def require_conversation_for_session(self) -> "MemoryRetrievalQuery":
        if MemoryScope.SESSION in self.scopes and self.conversation_id is None:
            raise ValueError("session retrieval requires conversation_id")
        return self


class MemoryRecallCandidate(BaseModel):
    """数据库已经完成权限过滤后的召回候选。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    memory_id: UUID
    content: str
    memory_type: MemoryType
    memory_scope: MemoryScope
    confidence_score: float = Field(ge=0, le=1)
    importance_score: float = Field(ge=0, le=1)
    source_reference: MemorySourceReference
    updated_at: datetime
    last_accessed_at: datetime | None
    access_count: int = Field(ge=0)
    keyword_score: float | None = None
    semantic_score: float | None = None

    @field_validator("updated_at", "last_accessed_at", mode="before")
    @classmethod
    def restore_utc(cls, value: datetime | None) -> datetime | None:
        from datetime import UTC

        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class MemoryRetrievalResult(BaseModel):
    """提供给 Agent Context Builder 的可追溯 Top-K Memory。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    memory_id: UUID
    content: str
    memory_type: MemoryType
    memory_scope: MemoryScope
    relevance_score: float = Field(ge=0, le=1)
    confidence_score: float = Field(ge=0, le=1)
    source_reference: MemorySourceReference
    keyword_score: float | None = Field(default=None, ge=0, le=1)
    semantic_score: float | None = Field(default=None, ge=-1, le=1)
    ranking_factors: dict[str, float]


class MemoryRetrievalResponse(BaseModel):
    """检索结果及透明降级、耗时和召回数量。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    results: tuple[MemoryRetrievalResult, ...]
    mode: MemoryRetrievalMode
    query_model: str | None = None
    semantic_status: str = Field(pattern="^(applied|skipped|unavailable)$")
    keyword_candidate_count: int = Field(ge=0)
    semantic_candidate_count: int = Field(ge=0)
    retrieval_ms: float = Field(ge=0)
