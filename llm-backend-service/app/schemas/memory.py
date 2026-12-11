"""Memory HTTP API 的请求与响应契约。"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from app.memory.core import MemoryScope, MemoryStatus, MemoryType
from app.memory.management import MemoryUserSettingView
from app.memory.retrieval import MemoryRetrievalMode, MemoryRetrievalResult


class MemoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: UUID | None = None
    memory_type: MemoryType
    memory_scope: MemoryScope
    content: str = Field(min_length=1, max_length=20_000)
    summary: str | None = Field(default=None, min_length=1, max_length=2_000)
    structured_data: dict[str, JsonValue] = Field(default_factory=dict)
    importance_score: float = Field(default=0.8, ge=0, le=1)
    confidence_score: float = Field(default=1.0, ge=0, le=1)
    expires_at: datetime | None = None
    confirm_conflict: bool = False

    @model_validator(mode="after")
    def validate_scope(self) -> "MemoryCreateRequest":
        if self.memory_scope is MemoryScope.SESSION and self.conversation_id is None:
            raise ValueError("session memory requires conversation_id")
        if self.memory_scope is MemoryScope.USER and self.conversation_id is not None:
            raise ValueError("user memory must not bind to a conversation")
        if self.expires_at is not None and (
            self.expires_at.tzinfo is None or self.expires_at.utcoffset() is None
        ):
            raise ValueError("expires_at must be timezone-aware")
        return self


class MemoryUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    content: str | None = Field(default=None, min_length=1, max_length=20_000)
    summary: str | None = Field(default=None, min_length=1, max_length=2_000)
    structured_data: dict[str, JsonValue] | None = None
    importance_score: float | None = Field(default=None, ge=0, le=1)
    confidence_score: float | None = Field(default=None, ge=0, le=1)
    expires_at: datetime | None = None
    clear_expiration: bool = False

    @model_validator(mode="after")
    def require_change(self) -> "MemoryUpdateRequest":
        changes = self.model_fields_set - {"expected_version"}
        if not changes:
            raise ValueError("at least one field must be updated")
        if self.expires_at is not None and (
            self.expires_at.tzinfo is None or self.expires_at.utcoffset() is None
        ):
            raise ValueError("expires_at must be timezone-aware")
        if self.clear_expiration and self.expires_at is not None:
            raise ValueError("clear_expiration conflicts with expires_at")
        return self


class MemoryDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)


class MemorySearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2_000)
    conversation_id: UUID | None = None
    scopes: tuple[MemoryScope, ...] = (MemoryScope.USER,)
    mode: MemoryRetrievalMode = MemoryRetrievalMode.HYBRID
    top_k: int | None = Field(default=None, ge=1, le=100)
    minimum_relevance: float | None = Field(default=None, ge=0, le=1)


class MemoryExtractRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: UUID
    model: str | None = Field(default=None, min_length=1, max_length=128)


class MemorySettingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    memory_enabled: bool
    auto_extract_enabled: bool
    allowed_types: tuple[MemoryType, ...]
    short_term_ttl_seconds: int = Field(ge=60)
    retrieval_top_k: int = Field(ge=1)
    context_token_budget: int = Field(ge=128)


class MemoryClearRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_scope: MemoryScope
    conversation_id: UUID | None = None

    @model_validator(mode="after")
    def validate_scope(self) -> "MemoryClearRequest":
        if self.memory_scope is MemoryScope.SESSION and self.conversation_id is None:
            raise ValueError("session clear requires conversation_id")
        if self.memory_scope is MemoryScope.USER and self.conversation_id is not None:
            raise ValueError("user clear must not include conversation_id")
        return self


class MemoryListResponse(BaseModel):
    items: list[dict]
    limit: int
    offset: int


class MemorySearchResponse(BaseModel):
    results: tuple[MemoryRetrievalResult, ...]
    mode: MemoryRetrievalMode
    semantic_status: str
    retrieval_ms: float

