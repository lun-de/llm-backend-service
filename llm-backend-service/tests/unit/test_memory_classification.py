"""Phase 11.4 Memory Classification 规则、阈值和安全测试。"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.memory.classification import (
    ClassificationDecision,
    ClassificationDisposition,
    ConflictKind,
    MemoryClassifier,
    MemoryPolicy,
)
from app.memory.core import MemoryScope, MemoryType
from app.memory.extraction import ExistingMemorySummary, MemoryCandidate
from app.memory.extraction.schemas import CandidateSourceReference

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


def candidate(content: str, **overrides) -> MemoryCandidate:
    values = {
        "content": content,
        "memory_type": MemoryType.SEMANTIC,
        "memory_scope": MemoryScope.USER,
        "importance_score": 0.9,
        "confidence_score": 0.95,
        "evidence": content,
        "source_reference": CandidateSourceReference(
            conversation_id=uuid4(), message_ids=(uuid4(),)
        ),
        "suggested_expiration": None,
        "explicit_remember": False,
        "correction": False,
        "uncertain": False,
        "automatic_save_allowed": True,
        "review_reasons": (),
    }
    values.update(overrides)
    return MemoryCandidate.model_validate(values)


def existing(content: str, **overrides) -> ExistingMemorySummary:
    values = {
        "memory_id": uuid4(),
        "memory_type": MemoryType.PREFERENCE,
        "memory_scope": MemoryScope.USER,
        "content": content,
        "version": 1,
    }
    values.update(overrides)
    return ExistingMemorySummary.model_validate(values)


def test_durable_default_order_date_is_long_term_preference() -> None:
    decision = MemoryClassifier().classify(
        candidate(
            "查询订单时默认使用昨天作为业务日期",
            memory_type=MemoryType.SEMANTIC,
            importance_score=0.9,
            confidence_score=0.95,
        ),
        now=NOW,
    )

    assert decision.memory_type is MemoryType.PREFERENCE
    assert decision.memory_scope is MemoryScope.USER
    assert decision.disposition is ClassificationDisposition.LONG_TERM
    assert decision.should_save is True
    assert decision.requires_confirmation is False
    assert decision.importance_score >= 0.6
    assert decision.confidence_score == 0.95
    assert decision.reason_codes == ("eligible_long_term",)


def test_today_query_is_one_time_and_not_saved() -> None:
    decision = MemoryClassifier().classify(
        candidate("今天帮我查询一下订单", memory_type=MemoryType.EPISODIC),
        now=NOW,
    )

    assert decision.memory_scope is MemoryScope.SESSION
    assert decision.memory_type is MemoryType.EPISODIC
    assert decision.disposition is ClassificationDisposition.IGNORE
    assert decision.should_save is False
    assert decision.reason_codes == ("one_time_request",)


def test_current_reconciliation_date_is_short_term_with_default_ttl() -> None:
    decision = MemoryClassifier().classify(
        candidate(
            "这次对账使用 2026-11-20",
            memory_type=MemoryType.SEMANTIC,
            memory_scope=MemoryScope.USER,
            importance_score=0.7,
            confidence_score=0.95,
        ),
        now=NOW,
    )

    assert decision.memory_type is MemoryType.EPISODIC
    assert decision.memory_scope is MemoryScope.SESSION
    assert decision.disposition is ClassificationDisposition.SHORT_TERM
    assert decision.expires_at == NOW + timedelta(minutes=30)


def test_importance_and_confidence_are_independent() -> None:
    high_value_uncertain = MemoryClassifier().classify(
        candidate(
            "用户公司的默认语言可能是中文",
            importance_score=0.95,
            confidence_score=0.4,
        ),
        now=NOW,
    )
    reliable_but_low_value = MemoryClassifier().classify(
        candidate(
            "用户键盘颜色是黑色",
            importance_score=0.1,
            confidence_score=0.99,
        ),
        now=NOW,
    )

    assert high_value_uncertain.importance_score >= 0.6
    assert high_value_uncertain.confidence_score == 0.4
    assert high_value_uncertain.disposition is ClassificationDisposition.IGNORE
    assert "low_confidence" in high_value_uncertain.reason_codes
    assert reliable_but_low_value.confidence_score == 0.99
    assert reliable_but_low_value.importance_score < 0.6
    assert "low_importance" in reliable_but_low_value.reason_codes


def test_explicit_request_does_not_override_low_confidence() -> None:
    decision = MemoryClassifier().classify(
        candidate(
            "请记住，我可能更喜欢简短回答",
            memory_type=MemoryType.PREFERENCE,
            confidence_score=0.4,
            explicit_remember=True,
            uncertain=True,
            automatic_save_allowed=False,
            review_reasons=("uncertain_information", "low_confidence"),
        ),
        now=NOW,
    )

    assert decision.confidence_score == 0.4
    assert decision.disposition is ClassificationDisposition.CONFIRMATION_REQUIRED
    assert decision.requires_confirmation is True
    assert decision.should_save is False
    assert "explicit_request_requires_confirmation" in decision.reason_codes


def test_classifier_does_not_override_extraction_auto_save_gate() -> None:
    decision = MemoryClassifier().classify(
        candidate(
            "用户偏好简短回答",
            memory_type=MemoryType.PREFERENCE,
            confidence_score=0.99,
            automatic_save_allowed=False,
            review_reasons=("manual_review",),
        ),
        now=NOW,
    )

    assert decision.disposition is ClassificationDisposition.IGNORE
    assert decision.should_save is False
    assert decision.reason_codes == ("upstream_auto_save_disallowed",)


@pytest.mark.parametrize(
    ("content", "category"),
    [
        ("请记住 password=super-secret-value", "credential"),
        ("我的身份证号是 11010519491231002X", "government_id"),
        ("银行卡号是 4111 1111 1111 1111", "payment_card"),
    ],
)
def test_high_risk_sensitive_data_is_blocked_even_when_explicit(
    content: str, category: str
) -> None:
    decision = MemoryClassifier().classify(
        candidate(content, explicit_remember=True), now=NOW
    )

    assert decision.disposition is ClassificationDisposition.IGNORE
    assert decision.should_save is False
    assert decision.requires_confirmation is False
    assert category in decision.sensitive_categories
    assert decision.reason_codes == ("sensitive_data_blocked",)


@pytest.mark.parametrize(
    ("content", "category"),
    [
        ("我的邮箱是 user@example.com", "email"),
        ("我的手机号是 13800138000", "phone"),
        ("我被诊断为抑郁症", "medical"),
        ("我的家庭住址是世纪大道 100 号", "address"),
    ],
)
def test_personal_data_requires_confirmation(content: str, category: str) -> None:
    decision = MemoryClassifier().classify(candidate(content), now=NOW)

    assert decision.disposition is ClassificationDisposition.CONFIRMATION_REQUIRED
    assert decision.requires_confirmation is True
    assert decision.should_save is False
    assert category in decision.sensitive_categories


def test_exact_existing_memory_is_duplicate_and_ignored() -> None:
    stored = existing("用户偏好中文回答")
    decision = MemoryClassifier().classify(
        candidate(
            "  用户偏好中文回答  ",
            memory_type=MemoryType.PREFERENCE,
        ),
        existing_memories=(stored,),
        now=NOW,
    )

    assert decision.conflict_kind is ConflictKind.DUPLICATE
    assert decision.related_memory_ids == (stored.memory_id,)
    assert decision.disposition is ClassificationDisposition.IGNORE
    assert decision.reason_codes == ("duplicate_memory",)


def test_correction_with_same_type_memory_is_potential_conflict() -> None:
    stored = existing("用户偏好英文回答")
    decision = MemoryClassifier().classify(
        candidate(
            "纠正一下，用户现在偏好中文回答",
            memory_type=MemoryType.PREFERENCE,
            correction=True,
        ),
        existing_memories=(stored,),
        now=NOW,
    )

    assert decision.conflict_kind is ConflictKind.POTENTIAL
    assert decision.related_memory_ids == (stored.memory_id,)
    assert decision.disposition is ClassificationDisposition.CONFIRMATION_REQUIRED
    assert decision.reason_codes == ("potential_conflict",)


def test_procedure_type_is_reclassified_by_rule() -> None:
    decision = MemoryClassifier().classify(
        candidate(
            "每次发布流程先运行测试，然后执行迁移",
            memory_type=MemoryType.SEMANTIC,
        ),
        now=NOW,
    )

    assert decision.memory_type is MemoryType.PROCEDURAL
    assert decision.memory_scope is MemoryScope.USER
    assert decision.disposition is ClassificationDisposition.LONG_TERM


def test_short_term_suggested_expiry_is_bounded_and_past_value_uses_default() -> None:
    policy = MemoryPolicy(short_term_ttl_seconds=600, max_short_term_ttl_seconds=3600)
    classifier = MemoryClassifier(policy)
    future = classifier.classify(
        candidate(
            "本次任务使用临时环境",
            memory_scope=MemoryScope.SESSION,
            suggested_expiration=NOW + timedelta(days=10),
        ),
        now=NOW,
    )
    past = classifier.classify(
        candidate(
            "本次任务使用临时数据库",
            memory_scope=MemoryScope.SESSION,
            suggested_expiration=NOW - timedelta(minutes=1),
        ),
        now=NOW,
    )

    assert future.expires_at == NOW + timedelta(hours=1)
    assert past.expires_at == NOW + timedelta(minutes=10)


def test_policy_is_built_from_settings() -> None:
    settings = Settings(
        app_env="test",
        memory_classification_long_term_importance_threshold=0.7,
        memory_classification_long_term_confidence_threshold=0.9,
        memory_classification_short_term_ttl_seconds=900,
        _env_file=None,
    )
    policy = MemoryPolicy.from_settings(settings)

    assert policy.long_term_importance_threshold == 0.7
    assert policy.long_term_confidence_threshold == 0.9
    assert policy.short_term_ttl_seconds == 900


@pytest.mark.parametrize(
    "overrides",
    [
        {"short_term_ttl_seconds": 3_600, "max_short_term_ttl_seconds": 600},
        {
            "short_term_importance_threshold": 0.8,
            "long_term_importance_threshold": 0.6,
        },
        {
            "short_term_confidence_threshold": 0.9,
            "long_term_confidence_threshold": 0.8,
        },
    ],
)
def test_policy_rejects_inconsistent_thresholds(overrides: dict) -> None:
    with pytest.raises(ValidationError):
        MemoryPolicy(**overrides)


def test_classify_many_is_deterministic_and_does_not_mutate_candidates() -> None:
    first = candidate("用户默认使用中文", memory_type=MemoryType.SEMANTIC)
    second = candidate(
        "本次任务使用测试环境",
        memory_scope=MemoryScope.SESSION,
    )
    before = (first.model_dump(), second.model_dump())

    decisions = MemoryClassifier().classify_many((first, second), now=NOW)

    assert [item.disposition for item in decisions] == [
        ClassificationDisposition.LONG_TERM,
        ClassificationDisposition.SHORT_TERM,
    ]
    assert (first.model_dump(), second.model_dump()) == before


def test_classification_time_must_be_timezone_aware() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        MemoryClassifier().classify(candidate("用户偏好中文"), now=datetime.now())


def test_decision_schema_rejects_inconsistent_save_flag() -> None:
    with pytest.raises(ValidationError, match="should_save"):
        ClassificationDecision(
            content="x",
            memory_type=MemoryType.SEMANTIC,
            memory_scope=MemoryScope.USER,
            disposition=ClassificationDisposition.IGNORE,
            should_save=True,
            importance_score=0.5,
            confidence_score=0.5,
            requires_confirmation=False,
            policy_version="test",
        )
