"""Memory Classification 的决策结构。"""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.memory.core import MemoryScope, MemoryType


class ClassificationDisposition(StrEnum):
    """分类阶段给 Storage 的明确动作建议。"""

    IGNORE = "ignore"
    SHORT_TERM = "short_term"
    LONG_TERM = "long_term"
    CONFIRMATION_REQUIRED = "confirmation_required"


class ConflictKind(StrEnum):
    """本阶段只识别重复和潜在冲突，不执行合并。"""

    NONE = "none"
    DUPLICATE = "duplicate"
    POTENTIAL = "potential"


class ClassificationDecision(BaseModel):
    """一个候选经过规则和安全策略后的不可变决策。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    content: str = Field(min_length=1, max_length=2_000)
    memory_type: MemoryType
    memory_scope: MemoryScope
    disposition: ClassificationDisposition
    should_save: bool
    importance_score: float = Field(ge=0, le=1)
    confidence_score: float = Field(ge=0, le=1)
    requires_confirmation: bool
    expires_at: datetime | None = None
    conflict_kind: ConflictKind = ConflictKind.NONE
    related_memory_ids: tuple[UUID, ...] = ()
    reason_codes: tuple[str, ...] = ()
    sensitive_categories: tuple[str, ...] = ()
    policy_version: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def validate_decision(self) -> "ClassificationDecision":
        if self.should_save != (
            self.disposition
            in {
                ClassificationDisposition.SHORT_TERM,
                ClassificationDisposition.LONG_TERM,
            }
        ):
            raise ValueError("should_save must match disposition")
        if self.requires_confirmation != (
            self.disposition == ClassificationDisposition.CONFIRMATION_REQUIRED
        ):
            raise ValueError("requires_confirmation must match disposition")
        if (
            self.memory_scope == MemoryScope.SESSION
            and self.disposition == ClassificationDisposition.LONG_TERM
        ):
            raise ValueError("session memory cannot be stored as long-term")
        if self.disposition == ClassificationDisposition.SHORT_TERM and self.expires_at is None:
            raise ValueError("short-term memory requires expires_at")
        if self.expires_at is not None and (
            self.expires_at.tzinfo is None or self.expires_at.utcoffset() is None
        ):
            raise ValueError("expires_at must be timezone-aware")
        if self.conflict_kind == ConflictKind.NONE and self.related_memory_ids:
            raise ValueError("non-conflicting decision cannot include related memories")
        if self.conflict_kind != ConflictKind.NONE and not self.related_memory_ids:
            raise ValueError("conflicting decision requires related memories")
        return self
