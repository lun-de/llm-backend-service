"""Phase 11.5 Memory Storage 事务、Embedding、版本和生命周期测试。"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.embedding.base import BaseEmbeddingProvider
from app.embedding.exceptions import EmbeddingUnavailableError
from app.embedding.service import EmbeddingService
from app.embedding.types import EmbeddingResponse
from app.memory.classification import (
    ClassificationDecision,
    ClassificationDisposition,
)
from app.memory.core import MemoryScope, MemorySourceType, MemoryStatus, MemoryType
from app.memory.storage import (
    DuplicateMemoryError,
    MemoryEmbeddingService,
    MemoryLifecycleService,
    MemoryNotFoundError,
    MemoryNotSavableError,
    MemoryRevision,
    MemorySaveCommand,
    MemoryStorageService,
    StaleMemoryVersionError,
)
from app.repositories.memory_repository import MemoryRepository

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


class RecordingEmbeddingProvider(BaseEmbeddingProvider):
    def __init__(self) -> None:
        self.inputs: list[str] = []
        self.fail = False

    async def embed(self, text: str) -> EmbeddingResponse:
        return await self.embed_batch([text])

    async def embed_batch(self, texts: list[str]) -> EmbeddingResponse:
        self.inputs.extend(texts)
        if self.fail:
            raise EmbeddingUnavailableError("embedding unavailable")
        vectors = [
            [float((len(text) + index) % 23) / 23 for index in range(512)]
            for text in texts
        ]
        return EmbeddingResponse(vectors, "storage-test-model", 512, len(texts))


@pytest.fixture
def provider() -> RecordingEmbeddingProvider:
    return RecordingEmbeddingProvider()


@pytest.fixture
def storage(
    db_session: AsyncSession, provider: RecordingEmbeddingProvider
) -> MemoryStorageService:
    embeddings = EmbeddingService(provider, batch_size=8, dimension=512)
    return MemoryStorageService(
        db_session,
        MemoryEmbeddingService(embeddings, provider_name="local_qwen"),
    )


def decision(
    content: str,
    *,
    scope: MemoryScope = MemoryScope.USER,
    disposition: ClassificationDisposition = ClassificationDisposition.LONG_TERM,
    expires_at: datetime | None = None,
) -> ClassificationDecision:
    return ClassificationDecision(
        content=content,
        memory_type=(
            MemoryType.EPISODIC
            if scope is MemoryScope.SESSION
            else MemoryType.PREFERENCE
        ),
        memory_scope=scope,
        disposition=disposition,
        should_save=disposition
        in {
            ClassificationDisposition.SHORT_TERM,
            ClassificationDisposition.LONG_TERM,
        },
        importance_score=0.8,
        confidence_score=0.95,
        requires_confirmation=(
            disposition is ClassificationDisposition.CONFIRMATION_REQUIRED
        ),
        expires_at=expires_at,
        reason_codes=("test",),
        policy_version="test-policy",
    )


def command(
    content: str,
    *,
    user_id: str = "user-a",
    conversation_id=None,
    scope: MemoryScope = MemoryScope.USER,
    disposition: ClassificationDisposition = ClassificationDisposition.LONG_TERM,
    expires_at: datetime | None = None,
) -> MemorySaveCommand:
    return MemorySaveCommand(
        user_id=user_id,
        conversation_id=conversation_id,
        decision=decision(
            content,
            scope=scope,
            disposition=disposition,
            expires_at=expires_at,
        ),
        source_type=MemorySourceType.EXPLICIT,
        source_reference={"request_id": str(uuid4())},
        structured_data={"source": "test"},
    )


def revision(content: str, *, expires_at: datetime | None = None) -> MemoryRevision:
    return MemoryRevision(
        content=content,
        structured_data={"revision": True},
        importance_score=0.9,
        confidence_score=0.98,
        source_type=MemorySourceType.EXPLICIT,
        source_reference={"request_id": str(uuid4())},
        expires_at=expires_at,
    )


async def test_save_long_term_memory_with_embedding_and_search_text(
    db_session: AsyncSession,
    storage: MemoryStorageService,
    provider: RecordingEmbeddingProvider,
) -> None:
    result = await storage.save(command("用户默认使用中文回答"))
    stored = await MemoryRepository(db_session).get_for_user(
        result.record.memory_id, "user-a"
    )

    assert result.created is True
    assert result.record.status is MemoryStatus.ACTIVE
    assert result.record.version == 1
    assert provider.inputs == ["用户默认使用中文回答"]
    assert stored is not None
    assert stored.embedding_provider == "local_qwen"
    assert stored.embedding_model == "storage-test-model"
    assert len(stored.embedding) == 512
    assert stored.search_vector == "用户默认使用中文回答"


async def test_save_is_idempotent_and_does_not_embed_duplicate_twice(
    storage: MemoryStorageService, provider: RecordingEmbeddingProvider
) -> None:
    first = await storage.save(command("用户偏好简短回答"))
    second = await storage.save(command("  用户偏好简短回答  "))

    assert first.created is True
    assert second.created is False
    assert second.record.memory_id == first.record.memory_id
    assert provider.inputs == ["用户偏好简短回答"]


async def test_non_savable_decision_is_rejected_without_embedding(
    storage: MemoryStorageService, provider: RecordingEmbeddingProvider
) -> None:
    with pytest.raises(MemoryNotSavableError):
        await storage.save(
            command(
                "一次性请求",
                disposition=ClassificationDisposition.IGNORE,
            )
        )

    assert provider.inputs == []


async def test_short_term_memory_requires_conversation_and_keeps_ttl(
    storage: MemoryStorageService,
) -> None:
    expires_at = NOW + timedelta(minutes=30)
    with pytest.raises(ValueError, match="conversation_id"):
        await storage.save(
            command(
                "本次任务使用测试环境",
                scope=MemoryScope.SESSION,
                disposition=ClassificationDisposition.SHORT_TERM,
                expires_at=expires_at,
            )
        )

    conversation_id = uuid4()
    result = await storage.save(
        command(
            "本次任务使用测试环境",
            conversation_id=conversation_id,
            scope=MemoryScope.SESSION,
            disposition=ClassificationDisposition.SHORT_TERM,
            expires_at=expires_at,
        )
    )
    assert result.record.conversation_id == conversation_id
    assert result.record.memory_scope is MemoryScope.SESSION
    assert result.record.expires_at == expires_at


async def test_embedding_failure_does_not_create_memory(
    db_session: AsyncSession,
    storage: MemoryStorageService,
    provider: RecordingEmbeddingProvider,
) -> None:
    provider.fail = True
    with pytest.raises(EmbeddingUnavailableError):
        await storage.save(command("用户长期偏好中文"))

    assert await MemoryRepository(db_session).count_for_user("user-a") == 0


async def test_revise_atomically_updates_embedding_and_version(
    db_session: AsyncSession,
    storage: MemoryStorageService,
) -> None:
    created = await storage.save(command("用户偏好中文回答"))
    old = await MemoryRepository(db_session).get_for_user(
        created.record.memory_id, "user-a"
    )
    old_embedding = list(old.embedding)

    updated = await storage.revise(
        memory_id=created.record.memory_id,
        user_id="user-a",
        expected_version=1,
        revision=revision("用户偏好简短中文回答"),
    )
    stored = await MemoryRepository(db_session).get_for_user(
        created.record.memory_id, "user-a"
    )

    assert updated.version == 2
    assert updated.content == "用户偏好简短中文回答"
    assert stored is not None
    assert stored.embedding != old_embedding
    assert stored.search_vector == "用户偏好简短中文回答"


async def test_revise_embedding_failure_preserves_existing_memory(
    db_session: AsyncSession,
    storage: MemoryStorageService,
    provider: RecordingEmbeddingProvider,
) -> None:
    created = await storage.save(command("用户偏好中文回答"))
    before = await MemoryRepository(db_session).get_for_user(
        created.record.memory_id, "user-a"
    )
    original_embedding = list(before.embedding)
    provider.fail = True

    with pytest.raises(EmbeddingUnavailableError):
        await storage.revise(
            memory_id=created.record.memory_id,
            user_id="user-a",
            expected_version=1,
            revision=revision("用户偏好英文回答"),
        )

    await db_session.rollback()
    current = await MemoryRepository(db_session).get_for_user(
        created.record.memory_id, "user-a"
    )
    assert current.content == "用户偏好中文回答"
    assert current.version == 1
    assert current.embedding == original_embedding


async def test_revise_rejects_stale_version_before_embedding(
    storage: MemoryStorageService, provider: RecordingEmbeddingProvider
) -> None:
    created = await storage.save(command("用户偏好中文回答"))
    provider.inputs.clear()

    with pytest.raises(StaleMemoryVersionError):
        await storage.revise(
            memory_id=created.record.memory_id,
            user_id="user-a",
            expected_version=99,
            revision=revision("用户偏好英文回答"),
        )
    assert provider.inputs == []


async def test_revise_duplicate_rolls_back_and_preserves_both_records(
    db_session: AsyncSession,
    storage: MemoryStorageService,
) -> None:
    first = await storage.save(command("用户偏好中文回答"))
    second = await storage.save(command("用户偏好英文回答"))

    with pytest.raises(DuplicateMemoryError):
        await storage.revise(
            memory_id=second.record.memory_id,
            user_id="user-a",
            expected_version=1,
            revision=revision("用户偏好中文回答"),
        )

    items = await MemoryRepository(db_session).list_for_user(
        "user-a", limit=10, offset=0
    )
    assert {item.content for item in items} == {
        "用户偏好中文回答",
        "用户偏好英文回答",
    }
    assert all(item.version == 1 for item in items)
    assert first.record.memory_id != second.record.memory_id


async def test_logical_delete_uses_owner_and_version(
    db_session: AsyncSession,
    storage: MemoryStorageService,
) -> None:
    created = await storage.save(command("用户偏好中文回答"))

    with pytest.raises(MemoryNotFoundError):
        await storage.delete(
            memory_id=created.record.memory_id,
            user_id="user-b",
            expected_version=1,
        )
    with pytest.raises(StaleMemoryVersionError):
        await storage.delete(
            memory_id=created.record.memory_id,
            user_id="user-a",
            expected_version=2,
        )

    deleted = await storage.delete(
        memory_id=created.record.memory_id,
        user_id="user-a",
        expected_version=1,
    )
    assert deleted.status is MemoryStatus.DELETED
    assert deleted.version == 2
    assert (
        await MemoryRepository(db_session).get_for_user(
            created.record.memory_id, "user-a"
        )
        is None
    )


async def test_lifecycle_expires_due_in_batches(
    db_session: AsyncSession,
    storage: MemoryStorageService,
) -> None:
    for index in range(3):
        await storage.save(
            command(
                f"长期配置 {index}",
                expires_at=NOW - timedelta(minutes=index + 1),
            )
        )
    await storage.save(command("尚未过期", expires_at=NOW + timedelta(hours=1)))
    lifecycle = MemoryLifecycleService(db_session)

    assert await lifecycle.expire_due(now=NOW, batch_size=2) == 2
    assert await lifecycle.expire_due(now=NOW, batch_size=2) == 1
    assert await lifecycle.expire_due(now=NOW, batch_size=2) == 0
    assert await MemoryRepository(db_session).count_for_user("user-a") == 1


async def test_conversation_completion_only_expires_owned_short_term_memory(
    db_session: AsyncSession,
    storage: MemoryStorageService,
) -> None:
    conversation_id = uuid4()
    short_a = await storage.save(
        command(
            "本次用户 A 的约束",
            conversation_id=conversation_id,
            scope=MemoryScope.SESSION,
            disposition=ClassificationDisposition.SHORT_TERM,
            expires_at=NOW + timedelta(hours=1),
        )
    )
    short_b = await storage.save(
        command(
            "本次用户 B 的约束",
            user_id="user-b",
            conversation_id=conversation_id,
            scope=MemoryScope.SESSION,
            disposition=ClassificationDisposition.SHORT_TERM,
            expires_at=NOW + timedelta(hours=1),
        )
    )
    long_a = await storage.save(command("用户 A 的长期偏好"))

    count = await MemoryLifecycleService(db_session).complete_conversation(
        user_id="user-a", conversation_id=conversation_id
    )

    assert count == 1
    assert (
        await MemoryRepository(db_session).get_for_user(
            short_a.record.memory_id, "user-a"
        )
    ).status == MemoryStatus.EXPIRED.value
    assert (
        await MemoryRepository(db_session).get_for_user(
            short_b.record.memory_id, "user-b"
        )
    ).status == MemoryStatus.ACTIVE.value
    assert (
        await MemoryRepository(db_session).get_for_user(
            long_a.record.memory_id, "user-a"
        )
    ).status == MemoryStatus.ACTIVE.value


def test_memory_embedding_service_requires_512_dimensions(
    provider: RecordingEmbeddingProvider,
) -> None:
    with pytest.raises(ValueError, match="512"):
        MemoryEmbeddingService(
            EmbeddingService(provider, batch_size=8, dimension=128),
            provider_name="local_qwen",
        )
