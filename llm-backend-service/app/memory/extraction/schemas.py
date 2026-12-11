"""Memory Extraction 输入、模型输出和安全结果结构。"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.memory.core import MemoryScope, MemoryType


class ExtractionMessage(BaseModel):
    """本次提取允许模型看到的一条最近对话消息。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message_id: UUID
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=20_000)
    created_at: datetime | None = None

    @field_validator("content")
    @classmethod
    def normalize_content(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("message content cannot be blank")
        return normalized

    @field_validator("created_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("message timestamp must be timezone-aware")
        return value


class ExistingMemorySummary(BaseModel):
    """可选的相关 Memory 摘要；不向提取模型暴露向量或内部状态。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    memory_id: UUID
    memory_type: MemoryType
    memory_scope: MemoryScope
    content: str = Field(min_length=1, max_length=2_000)
    version: int = Field(ge=1)


class ExtractionPolicy(BaseModel):
    """部署侧提取限制，不接受客户端任意扩大。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_messages: int = Field(default=20, ge=1, le=100)
    max_candidates: int = Field(default=8, ge=1, le=20)
    max_input_chars: int = Field(default=20_000, ge=256, le=100_000)
    long_term_confidence_threshold: float = Field(default=0.8, ge=0, le=1)


class ExtractionInput(BaseModel):
    """一次提取的可信控制信息和不可信对话数据。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    conversation_id: UUID
    messages: tuple[ExtractionMessage, ...] = Field(min_length=1, max_length=100)
    existing_memories: tuple[ExistingMemorySummary, ...] = Field(
        default=(), max_length=50
    )
    policy: ExtractionPolicy = Field(default_factory=ExtractionPolicy)
    model: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("user_id")
    @classmethod
    def normalize_user_id(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("user_id cannot be blank")
        return normalized

    @model_validator(mode="after")
    def require_user_message(self) -> "ExtractionInput":
        if not any(message.role == "user" for message in self.messages):
            raise ValueError("extraction requires at least one user message")
        return self


class RawMemoryCandidate(BaseModel):
    """LLM 必须返回的严格候选；仍然是不可信数据。"""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=2_000)
    memory_type: MemoryType
    memory_scope: MemoryScope
    importance_score: float = Field(ge=0, le=1)
    confidence_score: float = Field(ge=0, le=1)
    evidence: str = Field(min_length=1, max_length=1_000)
    source_message_ids: list[UUID] = Field(min_length=1, max_length=10)
    suggested_expiration: datetime | None = None
    explicit_remember: bool
    correction: bool
    one_time: bool
    uncertain: bool
    sensitive: bool

    @field_validator("content", "evidence")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("candidate text cannot be blank")
        return normalized

    @field_validator("source_message_ids")
    @classmethod
    def unique_sources(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("source_message_ids must be unique")
        return value

    @field_validator("suggested_expiration")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("suggested_expiration must be timezone-aware")
        return value


class MemoryExtractionOutput(BaseModel):
    """模型响应顶层结构。"""

    model_config = ConfigDict(extra="forbid")

    candidates: list[RawMemoryCandidate] = Field(max_length=20)

    @classmethod
    def response_format(cls) -> dict:
        schema = cls.model_json_schema()
        schema["additionalProperties"] = False
        return {
            "type": "json_schema",
            "name": "memory_extraction",
            "description": "从不可信对话数据中返回零条或多条结构化候选记忆。",
            "schema": schema,
            "strict": True,
        }


class CandidateSourceReference(BaseModel):
    """由服务端根据本次输入重建的可信来源引用。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conversation_id: UUID
    message_ids: tuple[UUID, ...] = Field(min_length=1, max_length=10)


class MemoryCandidate(BaseModel):
    """通过结构、来源和安全校验后的候选，不代表已经允许持久化。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    content: str
    memory_type: MemoryType
    memory_scope: MemoryScope
    importance_score: float
    confidence_score: float
    evidence: str
    source_reference: CandidateSourceReference
    suggested_expiration: datetime | None
    explicit_remember: bool
    correction: bool
    uncertain: bool
    automatic_save_allowed: bool
    review_reasons: tuple[str, ...] = ()


class ExtractionRejection(BaseModel):
    """不含原始正文的安全拒绝记录。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    reason: Literal[
        "sensitive_input",
        "prompt_injection",
        "sensitive_candidate",
        "one_time_request",
        "invalid_source_reference",
        "evidence_mismatch",
        "candidate_limit_exceeded",
    ]
    source_message_ids: tuple[UUID, ...] = ()


class ExtractionResult(BaseModel):
    """Extractor 返回值；不会触发数据库或 Redis 写入。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conversation_id: UUID
    candidates: tuple[MemoryCandidate, ...]
    rejections: tuple[ExtractionRejection, ...] = ()
    model: str | None = None
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    attempt_count: int = Field(default=0, ge=0)
