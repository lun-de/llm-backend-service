"""Memory 混合检索的可配置、归一化排序策略。"""

import math
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.config import Settings
from app.memory.retrieval.schemas import MemoryRecallCandidate


class MemoryRankingPolicy(BaseModel):
    """所有因素先归一化，再按权重求加权平均。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    semantic_weight: float = Field(default=0.45, ge=0, le=1)
    keyword_weight: float = Field(default=0.25, ge=0, le=1)
    importance_weight: float = Field(default=0.12, ge=0, le=1)
    confidence_weight: float = Field(default=0.10, ge=0, le=1)
    recency_weight: float = Field(default=0.05, ge=0, le=1)
    access_weight: float = Field(default=0.03, ge=0, le=1)
    recency_half_life_days: float = Field(default=30.0, gt=0, le=3_650)
    access_half_life_days: float = Field(default=7.0, gt=0, le=365)

    @model_validator(mode="after")
    def require_positive_weight(self) -> "MemoryRankingPolicy":
        if self.total_weight <= 0:
            raise ValueError("at least one ranking weight must be positive")
        return self

    @property
    def total_weight(self) -> float:
        return (
            self.semantic_weight
            + self.keyword_weight
            + self.importance_weight
            + self.confidence_weight
            + self.recency_weight
            + self.access_weight
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> "MemoryRankingPolicy":
        return cls(
            semantic_weight=settings.memory_retrieval_semantic_weight,
            keyword_weight=settings.memory_retrieval_keyword_weight,
            importance_weight=settings.memory_retrieval_importance_weight,
            confidence_weight=settings.memory_retrieval_confidence_weight,
            recency_weight=settings.memory_retrieval_recency_weight,
            access_weight=settings.memory_retrieval_access_weight,
            recency_half_life_days=settings.memory_retrieval_recency_half_life_days,
            access_half_life_days=settings.memory_retrieval_access_half_life_days,
        )

    def score(
        self, candidate: MemoryRecallCandidate, *, now: datetime
    ) -> tuple[float, dict[str, float]]:
        """返回最终 0..1 分数和可观测的归一化因素。"""

        semantic = (
            # cosine 已是有界相似度；负值和正交值没有正相关性，统一截为 0，
            # 避免把 similarity=0 错误映射成 0.5 后召回大量无关记忆。
            max(0.0, min(1.0, candidate.semantic_score))
            if candidate.semantic_score is not None
            else 0.0
        )
        keyword = max(0.0, min(1.0, candidate.keyword_score or 0.0))
        age_days = max(0.0, (now - candidate.updated_at).total_seconds() / 86_400)
        recency = math.exp(-math.log(2) * age_days / self.recency_half_life_days)
        if candidate.last_accessed_at is None:
            access_recency = 0.0
        else:
            access_age = max(
                0.0,
                (now - candidate.last_accessed_at).total_seconds() / 86_400,
            )
            access_recency = math.exp(
                -math.log(2) * access_age / self.access_half_life_days
            )
        # 访问次数使用饱和函数，避免高频旧记录无限放大。
        access_frequency = 1.0 - math.exp(-candidate.access_count / 5.0)
        access = max(access_recency, access_frequency)
        factors = {
            "semantic": round(semantic, 6),
            "keyword": round(keyword, 6),
            "importance": round(candidate.importance_score, 6),
            "confidence": round(candidate.confidence_score, 6),
            "recency": round(recency, 6),
            "access": round(access, 6),
        }
        weighted = (
            semantic * self.semantic_weight
            + keyword * self.keyword_weight
            + candidate.importance_score * self.importance_weight
            + candidate.confidence_score * self.confidence_weight
            + recency * self.recency_weight
            + access * self.access_weight
        ) / self.total_weight
        return round(max(0.0, min(1.0, weighted)), 6), factors
