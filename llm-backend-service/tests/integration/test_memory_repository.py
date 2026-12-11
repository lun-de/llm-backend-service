"""Phase 11.2 Memory Repository 和用户隔离测试。"""

from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.memory.core import (
    MemoryCreate,
    MemoryRecord,
    MemoryScope,
    MemorySourceType,
    MemoryType,
)
from app.repositories.memory_repository import MemoryRepository


def _draft(*, user_id: str, content: str = "用户偏好中文回答") -> MemoryCreate:
    return MemoryCreate(
        user_id=user_id,
        memory_type=MemoryType.PREFERENCE,
        memory_scope=MemoryScope.USER,
        content=content,
        structured_data={"language": "zh-CN"},
        importance_score=0.8,
        confidence_score=0.9,
        source_type=MemorySourceType.EXPLICIT,
        source_reference={"request_id": str(uuid4())},
    )


async def test_memory_repository_create_list_count_and_user_isolation(
    db_session: AsyncSession,
) -> None:
    repository = MemoryRepository(db_session)
    created = await repository.create(
        _draft(user_id="user-a"),
        embedding_provider="local_qwen",
        embedding_model="qwen3-embedding:0.6b",
    )
    await repository.create(
        _draft(user_id="user-b"),
        embedding_provider="local_qwen",
        embedding_model="qwen3-embedding:0.6b",
    )
    await db_session.commit()

    assert await repository.get_for_user(created.id, "user-a") is not None
    assert await repository.get_for_user(created.id, "user-b") is None
    snapshot = MemoryRecord.model_validate(created)
    assert snapshot.memory_id == created.id
    assert snapshot.user_id == "user-a"
    assert snapshot.memory_type == MemoryType.PREFERENCE
    assert await repository.count_for_user("user-a") == 1
    assert await repository.count_for_user("user-b") == 1
    assert [item.id for item in await repository.list_for_user(
        "user-a", limit=20, offset=0
    )] == [created.id]


async def test_memory_repository_filters_type_and_scope(db_session: AsyncSession) -> None:
    repository = MemoryRepository(db_session)
    await repository.create(
        _draft(user_id="user-a"),
        embedding_provider="local_qwen",
        embedding_model="qwen3-embedding:0.6b",
    )
    await repository.create(
        MemoryCreate(
            user_id="user-a",
            conversation_id=uuid4(),
            memory_type=MemoryType.EPISODIC,
            memory_scope=MemoryScope.SESSION,
            content="本次会话正在排查网络问题",
            importance_score=0.4,
            confidence_score=0.9,
            source_type=MemorySourceType.CONVERSATION,
            source_reference={"message_id": uuid4()},
        ),
        embedding_provider="local_qwen",
        embedding_model="qwen3-embedding:0.6b",
    )
    await db_session.commit()

    episodic = await repository.list_for_user(
        "user-a", limit=20, offset=0, memory_type=MemoryType.EPISODIC
    )
    session = await repository.list_for_user(
        "user-a", limit=20, offset=0, memory_scope=MemoryScope.SESSION
    )
    assert len(episodic) == 1
    assert len(session) == 1
    assert episodic[0].id == session[0].id


async def test_active_memory_exact_duplicate_is_rejected(db_session: AsyncSession) -> None:
    repository = MemoryRepository(db_session)
    await repository.create(
        _draft(user_id="user-a", content="偏好中文回答"),
        embedding_provider="local_qwen",
        embedding_model="qwen3-embedding:0.6b",
    )
    await db_session.commit()

    with pytest.raises(IntegrityError):
        await repository.create(
            _draft(user_id="user-a", content="  偏好中文回答  "),
            embedding_provider="local_qwen",
            embedding_model="qwen3-embedding:0.6b",
        )
    await db_session.rollback()


async def test_memory_repository_validates_embedding_dimension(
    db_session: AsyncSession,
) -> None:
    repository = MemoryRepository(db_session)
    with pytest.raises(ValueError, match="dimension"):
        await repository.create(
            _draft(user_id="user-a"),
            embedding_provider="local_qwen",
            embedding_model="qwen3-embedding:0.6b",
            embedding_dimension=1536,
        )
    with pytest.raises(ValueError, match="length"):
        await repository.create(
            _draft(user_id="user-a"),
            embedding_provider="local_qwen",
            embedding_model="qwen3-embedding:0.6b",
            embedding=[0.1] * 10,
        )
