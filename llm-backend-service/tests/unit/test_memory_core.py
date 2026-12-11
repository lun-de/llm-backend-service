"""Phase 11.2 Memory Core 领域结构测试。"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.memory.core import (
    MemoryCreate,
    MemoryScope,
    MemorySourceReference,
    MemorySourceType,
    MemoryType,
)
from app.memory.core.schemas import memory_content_hash, normalize_memory_content


def _draft(**overrides) -> MemoryCreate:
    values = {
        "user_id": "user-a",
        "memory_type": MemoryType.PREFERENCE,
        "memory_scope": MemoryScope.USER,
        "content": " 用户偏好使用中文回答。 ",
        "structured_data": {"language": "zh-CN"},
        "importance_score": 0.8,
        "confidence_score": 0.9,
        "source_type": MemorySourceType.EXPLICIT,
        "source_reference": {"request_id": "request-1"},
    }
    values.update(overrides)
    return MemoryCreate.model_validate(values)


def test_memory_type_and_scope_are_independent_dimensions() -> None:
    assert {item.value for item in MemoryType} == {
        "episodic",
        "semantic",
        "preference",
        "procedural",
    }
    # 当前身份模型没有 tenant，因此不能暴露无法正确授权的 tenant scope。
    assert {item.value for item in MemoryScope} == {"session", "user"}
    assert _draft().memory_scope == MemoryScope.USER


def test_memory_create_normalizes_content_and_builds_stable_hash() -> None:
    draft = _draft()
    assert draft.content == "用户偏好使用中文回答。"
    assert normalize_memory_content("  Hello\n  WORLD ") == "hello world"
    assert memory_content_hash(
        memory_type=MemoryType.PREFERENCE, content="Hello   WORLD"
    ) == memory_content_hash(
        memory_type=MemoryType.PREFERENCE, content=" hello world "
    )
    assert memory_content_hash(
        memory_type=MemoryType.SEMANTIC, content="hello world"
    ) != memory_content_hash(
        memory_type=MemoryType.PREFERENCE, content="hello world"
    )


def test_session_scope_requires_conversation() -> None:
    with pytest.raises(ValidationError, match="requires conversation_id"):
        _draft(memory_scope=MemoryScope.SESSION)
    conversation_id = uuid4()
    assert (
        _draft(
            memory_scope=MemoryScope.SESSION, conversation_id=conversation_id
        ).conversation_id
        == conversation_id
    )


@pytest.mark.parametrize("field", ["importance_score", "confidence_score"])
def test_scores_are_bounded(field: str) -> None:
    with pytest.raises(ValidationError):
        _draft(**{field: 1.01})


def test_expiry_requires_timezone() -> None:
    with pytest.raises(ValidationError, match="timezone-aware"):
        _draft(expires_at=datetime.now())
    expires_at = datetime.now(UTC) + timedelta(days=1)
    assert _draft(expires_at=expires_at).expires_at == expires_at


@pytest.mark.parametrize(
    "overrides",
    [
        {"content": "password=super-secret-value"},
        {"content": "Bearer abcdefghijklmnopqrstuvwxyz"},
        {"structured_data": {"api_key": "not-allowed"}},
        {"structured_data": {"nested": {"access-token": "not-allowed"}}},
    ],
)
def test_obvious_secrets_are_rejected(overrides: dict) -> None:
    with pytest.raises(ValidationError, match="secret|credentials"):
        _draft(**overrides)


def test_source_reference_requires_minimum_trace_identifier() -> None:
    with pytest.raises(ValidationError, match="at least one"):
        MemorySourceReference()
    message_id = uuid4()
    assert MemorySourceReference(message_id=message_id).message_id == message_id
