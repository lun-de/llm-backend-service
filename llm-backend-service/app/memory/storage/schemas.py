"""Memory Storage 命令与结果结构。"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

from app.memory.classification import ClassificationDecision
from app.memory.core import MemoryRecord, MemorySourceReference, MemorySourceType
from app.memory.core.security import validate_no_obvious_secret_text, validate_no_secret_keys


class MemorySaveCommand(BaseModel):
    """由可信编排层提交的保存命令；user_id 不能来自模型输出。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    conversation_id: UUID | None = None
    decision: ClassificationDecision
    source_type: MemorySourceType
    source_reference: MemorySourceReference
    summary: str | None = Field(default=None, min_length=1, max_length=2_000)
    structured_data: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("user_id")
    @classmethod
    def normalize_user_id(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("user_id cannot be blank")
        return normalized

    @field_validator("summary")
    @classmethod
    def validate_summary(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_no_obvious_secret_text(value.strip(), field_name="summary")

    @field_validator("structured_data")
    @classmethod
    def validate_structured_data(
        cls, value: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        return validate_no_secret_keys(value)


class MemoryRevision(BaseModel):
    """对有效 Memory 的完整新版本；身份、Type 和 Scope 保持不变。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    content: str = Field(min_length=1, max_length=20_000)
    summary: str | None = Field(default=None, min_length=1, max_length=2_000)
    structured_data: dict[str, JsonValue] = Field(default_factory=dict)
    importance_score: float = Field(ge=0, le=1)
    confidence_score: float = Field(ge=0, le=1)
    source_type: MemorySourceType
    source_reference: MemorySourceReference
    expires_at: datetime | None = None

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("content cannot be blank")
        return validate_no_obvious_secret_text(normalized, field_name="content")

    @field_validator("summary")
    @classmethod
    def validate_summary(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return validate_no_obvious_secret_text(value.strip(), field_name="summary")

    @field_validator("structured_data")
    @classmethod
    def validate_structured_data(
        cls, value: dict[str, JsonValue]
    ) -> dict[str, JsonValue]:
        return validate_no_secret_keys(value)

    @field_validator("expires_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("expires_at must be timezone-aware")
        return value


class MemorySaveResult(BaseModel):
    """幂等保存结果；created=false 表示复用了已有有效记录。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record: MemoryRecord
    created: bool


class MemoryEmbedding(BaseModel):
    """通过维度和有限数校验后的 Memory 向量。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    vector: tuple[float, ...] = Field(min_length=512, max_length=512)
    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=255)
    dimension: int = Field(default=512, ge=512, le=512)
    usage_tokens: int = Field(default=0, ge=0)
