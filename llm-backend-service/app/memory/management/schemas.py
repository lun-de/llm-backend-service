"""Memory Manager 的命令、结果、审计和用户设置结构。"""

from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.memory.core import MemoryRecord, MemoryScope, MemoryType
from app.memory.storage import MemorySaveCommand


class MemoryWriteAction(StrEnum):
    INSERT = "insert"
    UPDATE = "update"
    MERGE = "merge"
    SUPERSEDE = "supersede"
    EXPIRE = "expire"
    DELETE = "delete"
    CONFIRMATION_REQUIRED = "confirmation_required"
    REJECTED = "rejected"


class MemoryActorType(StrEnum):
    USER = "user"
    SYSTEM = "system"
    AGENT = "agent"


class MemoryManagementCommand(BaseModel):
    """分类结果进入统一写入口时附加的冲突和审计控制信息。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    save: MemorySaveCommand
    request_id: str = Field(min_length=1, max_length=128)
    actor_type: MemoryActorType = MemoryActorType.SYSTEM
    automatic: bool = True
    correction: bool = False
    confirmed: bool = False


class MemoryWriteResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action: MemoryWriteAction
    record: MemoryRecord | None = None
    related_memory_id: UUID | None = None
    similarity: float | None = Field(default=None, ge=-1, le=1)
    requires_confirmation: bool = False
    reason_code: str = Field(min_length=1, max_length=128)


class MemoryUserSettingView(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)

    user_id: str
    memory_enabled: bool
    auto_extract_enabled: bool
    allowed_types: tuple[MemoryType, ...]
    short_term_ttl_seconds: int
    retrieval_top_k: int
    context_token_budget: int
    sensitive_policy: str
    version: int
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at", mode="before")
    @classmethod
    def restore_utc(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class MemoryUserSettingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    expected_version: int = Field(ge=1)
    memory_enabled: bool
    auto_extract_enabled: bool
    allowed_types: tuple[MemoryType, ...]
    short_term_ttl_seconds: int = Field(ge=60)
    retrieval_top_k: int = Field(ge=1)
    context_token_budget: int = Field(ge=128)

    @field_validator("allowed_types")
    @classmethod
    def unique_types(cls, value: tuple[MemoryType, ...]) -> tuple[MemoryType, ...]:
        if not value:
            raise ValueError("at least one Memory type must be allowed")
        return tuple(dict.fromkeys(value))


class MemoryAuditView(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)

    event_id: UUID = Field(validation_alias="id")
    memory_id: UUID | None
    request_id: str
    event_type: str
    actor_type: str
    old_version: int | None
    new_version: int | None
    reason_code: str
    event_data: dict
    created_at: datetime

    @field_validator("created_at", mode="before")
    @classmethod
    def restore_utc(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value
