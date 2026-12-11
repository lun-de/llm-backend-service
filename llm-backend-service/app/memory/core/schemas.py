"""Memory Core 的 Pydantic 领域结构，不直接暴露 ORM 对象。"""

import hashlib
import re
from datetime import UTC, datetime
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

from app.memory.core.enums import MemoryScope, MemorySourceType, MemoryStatus, MemoryType
from app.memory.core.security import validate_no_obvious_secret_text, validate_no_secret_keys

_WHITESPACE = re.compile(r"\s+")


def normalize_memory_content(value: str) -> str:
    """生成稳定的去重文本；不改变最终展示内容。"""

    return _WHITESPACE.sub(" ", value.strip()).casefold()


def memory_content_hash(*, memory_type: MemoryType, content: str) -> str:
    """类型和规范化内容共同参与 SHA-256，避免不同语义类型互相去重。"""

    normalized = normalize_memory_content(content)
    return hashlib.sha256(f"{memory_type.value}\0{normalized}".encode()).hexdigest()


class MemorySourceReference(BaseModel):
    """最小来源引用；这里只保存标识，不复制完整原始对话。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message_id: UUID | None = None
    agent_task_id: UUID | None = None
    request_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def require_reference(self) -> "MemorySourceReference":
        if self.message_id is None and self.agent_task_id is None and self.request_id is None:
            raise ValueError("at least one source reference is required")
        return self


class MemoryCreate(BaseModel):
    """应用内部创建长期记忆时必须先通过的严格输入结构。

    `user_id` 来自可信认证/编排上下文。未来 HTTP Schema 不得让客户端提交它来
    决定数据归属。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    conversation_id: UUID | None = None
    memory_type: MemoryType
    memory_scope: MemoryScope
    content: str = Field(min_length=1, max_length=20_000)
    summary: str | None = Field(default=None, min_length=1, max_length=2_000)
    structured_data: dict[str, JsonValue] = Field(default_factory=dict)
    importance_score: float = Field(ge=0, le=1)
    confidence_score: float = Field(ge=0, le=1)
    source_type: MemorySourceType
    source_reference: MemorySourceReference
    expires_at: datetime | None = None

    @field_validator("user_id", "content")
    @classmethod
    def normalize_required_text(cls, value: str, info) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError(f"{info.field_name} cannot be blank")
        if info.field_name == "content":
            validate_no_obvious_secret_text(normalized, field_name="content")
        return normalized

    @field_validator("summary")
    @classmethod
    def normalize_summary(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("summary cannot be blank")
        return validate_no_obvious_secret_text(normalized, field_name="summary")

    @field_validator("structured_data")
    @classmethod
    def reject_secret_data(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        return validate_no_secret_keys(value)

    @field_validator("expires_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("expires_at must be timezone-aware")
        return value

    @model_validator(mode="after")
    def validate_scope(self) -> "MemoryCreate":
        if self.memory_scope == MemoryScope.SESSION and self.conversation_id is None:
            raise ValueError("session-scoped memory requires conversation_id")
        return self


class MemoryRecord(BaseModel):
    """不包含向量和全文索引内部字段的公开领域快照。"""

    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)

    memory_id: UUID = Field(validation_alias="id")
    user_id: str
    conversation_id: UUID | None
    memory_type: MemoryType
    memory_scope: MemoryScope
    content: str
    summary: str | None
    structured_data: dict[str, JsonValue]
    importance_score: float
    confidence_score: float
    source_type: MemorySourceType
    source_reference: MemorySourceReference
    status: MemoryStatus
    created_at: datetime
    updated_at: datetime
    expires_at: datetime | None
    last_accessed_at: datetime | None
    access_count: int = Field(ge=0)
    version: int = Field(ge=1)
    supersedes_id: UUID | None = None
    deleted_at: datetime | None = None

    @field_validator(
        "created_at",
        "updated_at",
        "expires_at",
        "last_accessed_at",
        "deleted_at",
        mode="before",
    )
    @classmethod
    def restore_database_timezone(
        cls, value: datetime | None
    ) -> datetime | None:
        """SQLite 会丢失 timezone 标记；应用写入值统一按 UTC 解释。"""

        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value
