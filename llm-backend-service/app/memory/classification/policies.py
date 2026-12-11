"""Memory Classification 的部署策略和敏感信息规则。"""

import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.config import Settings
from app.memory.core.security import validate_no_obvious_secret_text


@dataclass(frozen=True, slots=True)
class SafetyAssessment:
    """敏感信息检查结果；只保存类别，不复制命中正文。"""

    blocked: bool
    confirmation_required: bool
    categories: tuple[str, ...]


class MemoryPolicy(BaseModel):
    """重要性、置信度、TTL 和敏感信息的集中策略。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str = Field(default="memory-policy-v1", min_length=1, max_length=64)
    long_term_importance_threshold: float = Field(default=0.60, ge=0, le=1)
    long_term_confidence_threshold: float = Field(default=0.80, ge=0, le=1)
    short_term_importance_threshold: float = Field(default=0.30, ge=0, le=1)
    short_term_confidence_threshold: float = Field(default=0.50, ge=0, le=1)
    short_term_ttl_seconds: int = Field(default=1_800, ge=60, le=86_400)
    max_short_term_ttl_seconds: int = Field(default=86_400, ge=60, le=604_800)

    @model_validator(mode="after")
    def validate_thresholds_and_ttl(self) -> "MemoryPolicy":
        """拒绝自相矛盾的部署策略，避免运行时产生不可预测分类。"""

        if self.short_term_ttl_seconds > self.max_short_term_ttl_seconds:
            raise ValueError("short-term TTL cannot exceed its maximum")
        if (
            self.short_term_importance_threshold
            > self.long_term_importance_threshold
        ):
            raise ValueError(
                "short-term importance threshold cannot exceed long-term threshold"
            )
        if self.short_term_confidence_threshold > self.long_term_confidence_threshold:
            raise ValueError(
                "short-term confidence threshold cannot exceed long-term threshold"
            )
        return self

    @classmethod
    def from_settings(cls, settings: Settings) -> "MemoryPolicy":
        return cls(
            long_term_importance_threshold=(
                settings.memory_classification_long_term_importance_threshold
            ),
            long_term_confidence_threshold=(
                settings.memory_classification_long_term_confidence_threshold
            ),
            short_term_importance_threshold=(
                settings.memory_classification_short_term_importance_threshold
            ),
            short_term_confidence_threshold=(
                settings.memory_classification_short_term_confidence_threshold
            ),
            short_term_ttl_seconds=settings.memory_classification_short_term_ttl_seconds,
            max_short_term_ttl_seconds=(
                settings.memory_classification_max_short_term_ttl_seconds
            ),
        )

    def assess_safety(self, *texts: str) -> SafetyAssessment:
        """秘密/财务/证件强制阻断，联系方式默认要求用户确认。"""

        categories: list[str] = []
        joined = "\n".join(texts)
        try:
            validate_no_obvious_secret_text(joined, field_name="memory")
        except ValueError:
            categories.append("credential")
        if _PRIVATE_ID.search(joined):
            categories.append("government_id")
        if any(_luhn_valid(value) for value in _PAYMENT_CARD.findall(joined)):
            categories.append("payment_card")
        if _EMAIL.search(joined):
            categories.append("email")
        if _PHONE.search(joined):
            categories.append("phone")
        if _MEDICAL.search(joined):
            categories.append("medical")
        if _ADDRESS.search(joined):
            categories.append("address")
        unique = tuple(dict.fromkeys(categories))
        blocked = any(
            category in {"credential", "government_id", "payment_card"}
            for category in unique
        )
        confirmation = bool(unique) and not blocked
        return SafetyAssessment(blocked, confirmation, unique)


_PRIVATE_ID = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
_PAYMENT_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){15,18}\d(?!\d)")
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_PHONE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)")
_MEDICAL = re.compile(
    r"(?:诊断为|病历|处方|患有|HIV|艾滋|癌症|抑郁症)", re.IGNORECASE
)
_ADDRESS = re.compile(r"(?:家庭住址|家庭地址|居住地址|住在.{0,50}(?:路|街|号))")


def _luhn_valid(raw: str) -> bool:
    digits = [int(value) for value in raw if value.isdigit()]
    if not 16 <= len(digits) <= 19:
        return False
    checksum = 0
    parity = len(digits) % 2
    for index, value in enumerate(digits):
        if index % 2 == parity:
            value *= 2
            if value > 9:
                value -= 9
        checksum += value
    return checksum % 10 == 0
