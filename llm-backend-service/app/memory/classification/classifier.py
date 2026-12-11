"""基于安全、语义规则和独立阈值的候选 Memory 分类器。"""

import re
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.memory.classification.policies import MemoryPolicy
from app.memory.classification.schemas import (
    ClassificationDecision,
    ClassificationDisposition,
    ConflictKind,
)
from app.memory.core import MemoryScope, MemoryType
from app.memory.core.schemas import normalize_memory_content
from app.memory.extraction import ExistingMemorySummary, MemoryCandidate

_SESSION_PATTERNS = (
    re.compile(r"(?:这次|本次|今天|当前任务|临时|此次)"),
    re.compile(r"\b(?:this time|today|current task|temporary)\b", re.IGNORECASE),
)
_DURABLE_PATTERNS = (
    re.compile(r"(?:以后|一直|长期|默认|每次|通常)"),
    re.compile(r"\b(?:always|default|from now on|usually)\b", re.IGNORECASE),
)
_PREFERENCE_PATTERNS = (
    re.compile(r"(?:偏好|喜欢|希望|默认)"),
    re.compile(r"\b(?:prefer|preference|default)\b", re.IGNORECASE),
)
_PROCEDURAL_PATTERNS = (
    re.compile(r"(?:流程|步骤|操作习惯|每次.+(?:先|再|然后))"),
    re.compile(r"\b(?:workflow|procedure|steps)\b", re.IGNORECASE),
)
_ONE_TIME_REQUEST_PATTERNS = (
    re.compile(r"(?:今天)?(?:帮我)?(?:查一下|查询一下|看一下|告诉我(?:一下)?)"),
    re.compile(r"\b(?:check|look up|tell me)\b.+\b(?:today|now)\b", re.IGNORECASE),
)

_TYPE_BASE_IMPORTANCE = {
    MemoryType.EPISODIC: 0.40,
    MemoryType.SEMANTIC: 0.60,
    MemoryType.PREFERENCE: 0.70,
    MemoryType.PROCEDURAL: 0.75,
}


class MemoryClassifier:
    """不调用 LLM、不写存储的确定性分类决策器。"""

    def __init__(self, policy: MemoryPolicy | None = None) -> None:
        self.policy = policy or MemoryPolicy()

    def classify(
        self,
        candidate: MemoryCandidate,
        *,
        existing_memories: tuple[ExistingMemorySummary, ...] = (),
        now: datetime | None = None,
    ) -> ClassificationDecision:
        current_time = now or datetime.now(UTC)
        if current_time.tzinfo is None or current_time.utcoffset() is None:
            raise ValueError("classification time must be timezone-aware")
        texts = (candidate.content, candidate.evidence)
        memory_type = self._resolve_type(candidate, texts)
        memory_scope = self._resolve_scope(candidate, texts)
        importance = self._importance(candidate, memory_type, memory_scope)
        confidence = self._confidence(candidate)
        safety = self.policy.assess_safety(*texts)
        conflict_kind, related_ids = self._conflict(
            candidate,
            memory_type=memory_type,
            memory_scope=memory_scope,
            existing_memories=existing_memories,
        )
        reasons: list[str] = []

        if safety.blocked:
            reasons.append("sensitive_data_blocked")
            return self._decision(
                candidate,
                memory_type=memory_type,
                memory_scope=memory_scope,
                disposition=ClassificationDisposition.IGNORE,
                importance=importance,
                confidence=confidence,
                expires_at=None,
                conflict_kind=conflict_kind,
                related_ids=related_ids,
                reasons=reasons,
                sensitive_categories=safety.categories,
            )
        if safety.confirmation_required:
            reasons.append("sensitive_data_confirmation_required")
            return self._decision(
                candidate,
                memory_type=memory_type,
                memory_scope=memory_scope,
                disposition=ClassificationDisposition.CONFIRMATION_REQUIRED,
                importance=importance,
                confidence=confidence,
                expires_at=None,
                conflict_kind=conflict_kind,
                related_ids=related_ids,
                reasons=reasons,
                sensitive_categories=safety.categories,
            )
        # Extraction 的门禁是分类器的上游安全约束。即使当前分数达到阈值，
        # 分类阶段也不能把已经标记为“不可自动保存”的候选重新放行。
        if not candidate.automatic_save_allowed:
            reasons.append("upstream_auto_save_disallowed")
            threshold = (
                self.policy.short_term_confidence_threshold
                if memory_scope == MemoryScope.SESSION
                else self.policy.long_term_confidence_threshold
            )
            if confidence < threshold or candidate.uncertain:
                reasons.append("low_confidence")
            disposition = (
                ClassificationDisposition.CONFIRMATION_REQUIRED
                if candidate.explicit_remember
                else ClassificationDisposition.IGNORE
            )
            if candidate.explicit_remember:
                reasons.append("explicit_request_requires_confirmation")
            return self._decision(
                candidate,
                memory_type=memory_type,
                memory_scope=memory_scope,
                disposition=disposition,
                importance=importance,
                confidence=confidence,
                expires_at=None,
                conflict_kind=conflict_kind,
                related_ids=related_ids,
                reasons=reasons,
            )
        if conflict_kind == ConflictKind.DUPLICATE:
            reasons.append("duplicate_memory")
            return self._decision(
                candidate,
                memory_type=memory_type,
                memory_scope=memory_scope,
                disposition=ClassificationDisposition.IGNORE,
                importance=importance,
                confidence=confidence,
                expires_at=None,
                conflict_kind=conflict_kind,
                related_ids=related_ids,
                reasons=reasons,
            )
        if conflict_kind == ConflictKind.POTENTIAL:
            reasons.append("potential_conflict")
            return self._decision(
                candidate,
                memory_type=memory_type,
                memory_scope=memory_scope,
                disposition=ClassificationDisposition.CONFIRMATION_REQUIRED,
                importance=importance,
                confidence=confidence,
                expires_at=None,
                conflict_kind=conflict_kind,
                related_ids=related_ids,
                reasons=reasons,
            )
        if self._matches(texts, _ONE_TIME_REQUEST_PATTERNS) and not candidate.explicit_remember:
            reasons.append("one_time_request")
            return self._decision(
                candidate,
                memory_type=memory_type,
                memory_scope=memory_scope,
                disposition=ClassificationDisposition.IGNORE,
                importance=importance,
                confidence=confidence,
                expires_at=None,
                reasons=reasons,
            )

        if memory_scope == MemoryScope.SESSION:
            if (
                importance >= self.policy.short_term_importance_threshold
                and confidence >= self.policy.short_term_confidence_threshold
                and not candidate.uncertain
            ):
                reasons.append("eligible_short_term")
                return self._decision(
                    candidate,
                    memory_type=memory_type,
                    memory_scope=memory_scope,
                    disposition=ClassificationDisposition.SHORT_TERM,
                    importance=importance,
                    confidence=confidence,
                    expires_at=self._short_term_expiry(candidate, current_time),
                    reasons=reasons,
                )
            return self._below_threshold_decision(
                candidate,
                memory_type=memory_type,
                memory_scope=memory_scope,
                importance=importance,
                confidence=confidence,
                short_term=True,
            )

        if (
            importance >= self.policy.long_term_importance_threshold
            and confidence >= self.policy.long_term_confidence_threshold
            and not candidate.uncertain
        ):
            reasons.append("eligible_long_term")
            return self._decision(
                candidate,
                memory_type=memory_type,
                memory_scope=memory_scope,
                disposition=ClassificationDisposition.LONG_TERM,
                importance=importance,
                confidence=confidence,
                expires_at=self._valid_future_expiry(
                    candidate.suggested_expiration, current_time
                ),
                reasons=reasons,
            )
        return self._below_threshold_decision(
            candidate,
            memory_type=memory_type,
            memory_scope=memory_scope,
            importance=importance,
            confidence=confidence,
            short_term=False,
        )

    def classify_many(
        self,
        candidates: tuple[MemoryCandidate, ...],
        *,
        existing_memories: tuple[ExistingMemorySummary, ...] = (),
        now: datetime | None = None,
    ) -> tuple[ClassificationDecision, ...]:
        current_time = now or datetime.now(UTC)
        return tuple(
            self.classify(
                candidate,
                existing_memories=existing_memories,
                now=current_time,
            )
            for candidate in candidates
        )

    @staticmethod
    def _resolve_type(
        candidate: MemoryCandidate, texts: tuple[str, ...]
    ) -> MemoryType:
        if MemoryClassifier._matches(texts, _PROCEDURAL_PATTERNS):
            return MemoryType.PROCEDURAL
        if MemoryClassifier._matches(texts, _PREFERENCE_PATTERNS):
            return MemoryType.PREFERENCE
        if MemoryClassifier._matches(texts, _SESSION_PATTERNS):
            return MemoryType.EPISODIC
        return candidate.memory_type

    @staticmethod
    def _resolve_scope(
        candidate: MemoryCandidate, texts: tuple[str, ...]
    ) -> MemoryScope:
        if MemoryClassifier._matches(texts, _SESSION_PATTERNS):
            return MemoryScope.SESSION
        if candidate.explicit_remember or MemoryClassifier._matches(
            texts, _DURABLE_PATTERNS
        ):
            return MemoryScope.USER
        return candidate.memory_scope

    @staticmethod
    def _importance(
        candidate: MemoryCandidate,
        memory_type: MemoryType,
        memory_scope: MemoryScope,
    ) -> float:
        rule_score = _TYPE_BASE_IMPORTANCE[memory_type]
        if candidate.explicit_remember:
            rule_score += 0.10
        if candidate.correction:
            rule_score += 0.05
        if memory_scope == MemoryScope.USER:
            rule_score += 0.05
        return round(min(1.0, (candidate.importance_score + min(rule_score, 1.0)) / 2), 3)

    @staticmethod
    def _confidence(candidate: MemoryCandidate) -> float:
        # 明确保存意图影响价值，不会把不可靠事实“抬高”为高置信度。
        if candidate.uncertain:
            return round(min(candidate.confidence_score, 0.49), 3)
        return round(candidate.confidence_score, 3)

    def _below_threshold_decision(
        self,
        candidate: MemoryCandidate,
        *,
        memory_type: MemoryType,
        memory_scope: MemoryScope,
        importance: float,
        confidence: float,
        short_term: bool,
    ) -> ClassificationDecision:
        reasons: list[str] = []
        importance_threshold = (
            self.policy.short_term_importance_threshold
            if short_term
            else self.policy.long_term_importance_threshold
        )
        confidence_threshold = (
            self.policy.short_term_confidence_threshold
            if short_term
            else self.policy.long_term_confidence_threshold
        )
        if importance < importance_threshold:
            reasons.append("low_importance")
        if confidence < confidence_threshold or candidate.uncertain:
            reasons.append("low_confidence")
        disposition = (
            ClassificationDisposition.CONFIRMATION_REQUIRED
            if candidate.explicit_remember
            else ClassificationDisposition.IGNORE
        )
        if candidate.explicit_remember:
            reasons.append("explicit_request_requires_confirmation")
        return self._decision(
            candidate,
            memory_type=memory_type,
            memory_scope=memory_scope,
            disposition=disposition,
            importance=importance,
            confidence=confidence,
            expires_at=None,
            reasons=reasons,
        )

    def _conflict(
        self,
        candidate: MemoryCandidate,
        *,
        memory_type: MemoryType,
        memory_scope: MemoryScope,
        existing_memories: tuple[ExistingMemorySummary, ...],
    ) -> tuple[ConflictKind, tuple[UUID, ...]]:
        comparable = tuple(
            item
            for item in existing_memories
            if item.memory_type == memory_type and item.memory_scope == memory_scope
        )
        normalized = normalize_memory_content(candidate.content)
        duplicates = tuple(
            item.memory_id
            for item in comparable
            if normalize_memory_content(item.content) == normalized
        )
        if duplicates:
            return ConflictKind.DUPLICATE, duplicates
        if candidate.correction and comparable:
            return ConflictKind.POTENTIAL, tuple(item.memory_id for item in comparable)
        return ConflictKind.NONE, ()

    def _short_term_expiry(
        self, candidate: MemoryCandidate, now: datetime
    ) -> datetime:
        suggested = self._valid_future_expiry(candidate.suggested_expiration, now)
        maximum = now + timedelta(seconds=self.policy.max_short_term_ttl_seconds)
        if suggested is not None:
            return min(suggested, maximum)
        return now + timedelta(seconds=self.policy.short_term_ttl_seconds)

    @staticmethod
    def _valid_future_expiry(
        suggested: datetime | None, now: datetime
    ) -> datetime | None:
        if suggested is None or suggested <= now:
            return None
        return suggested

    @staticmethod
    def _matches(
        texts: tuple[str, ...], patterns: tuple[re.Pattern[str], ...]
    ) -> bool:
        return any(pattern.search(text) for text in texts for pattern in patterns)

    def _decision(
        self,
        candidate: MemoryCandidate,
        *,
        memory_type: MemoryType,
        memory_scope: MemoryScope,
        disposition: ClassificationDisposition,
        importance: float,
        confidence: float,
        expires_at: datetime | None,
        conflict_kind: ConflictKind = ConflictKind.NONE,
        related_ids: tuple[UUID, ...] = (),
        reasons: list[str],
        sensitive_categories: tuple[str, ...] = (),
    ) -> ClassificationDecision:
        return ClassificationDecision(
            content=candidate.content,
            memory_type=memory_type,
            memory_scope=memory_scope,
            disposition=disposition,
            should_save=disposition
            in {
                ClassificationDisposition.SHORT_TERM,
                ClassificationDisposition.LONG_TERM,
            },
            importance_score=importance,
            confidence_score=confidence,
            requires_confirmation=(
                disposition == ClassificationDisposition.CONFIRMATION_REQUIRED
            ),
            expires_at=expires_at,
            conflict_kind=conflict_kind,
            related_memory_ids=related_ids,
            reason_codes=tuple(reasons),
            sensitive_categories=sensitive_categories,
            policy_version=self.policy.version,
        )
