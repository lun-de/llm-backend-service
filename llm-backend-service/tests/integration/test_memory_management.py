"""Phase 11.7 Memory Manager 去重、冲突、版本、审计和用户控制测试。"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.embedding.base import BaseEmbeddingProvider
from app.embedding.exceptions import EmbeddingUnavailableError
from app.embedding.service import EmbeddingService
from app.embedding.types import EmbeddingResponse
from app.memory.classification import ClassificationDecision, ClassificationDisposition
from app.memory.core import MemoryScope, MemorySourceType, MemoryStatus, MemoryType
from app.memory.management import (
    MemoryActorType,
    MemoryManagementCommand,
    MemoryManager,
    MemoryUserSettingUpdate,
    MemoryWriteAction,
)
from app.memory.retrieval import MemoryRetrievalMode, MemoryRetrievalQuery, MemoryRetriever
from app.memory.storage import (
    MemoryEmbeddingService,
    MemoryNotFoundError,
    MemoryRevision,
    MemorySaveCommand,
    StaleMemoryVersionError,
)
from app.models.memory import Memory
from app.repositories.memory_repository import MemoryRepository

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


class ManagementEmbeddingProvider(BaseEmbeddingProvider):
    """按主题输出正交向量，精确控制语义重复和冲突测试。"""

    def __init__(self) -> None:
        self.inputs: list[str] = []
        self.fail = False

    async def embed(self, text: str) -> EmbeddingResponse:
        return await self.embed_batch([text])

    async def embed_batch(self, texts: list[str]) -> EmbeddingResponse:
        self.inputs.extend(texts)
        if self.fail:
            raise EmbeddingUnavailableError("test unavailable")
        return EmbeddingResponse(
            [self._vector(text) for text in texts],
            "management-test-model",
            512,
            len(texts),
        )

    @staticmethod
    def _vector(text: str) -> list[float]:
        vector = [0.0] * 512
        if "Python" in text or "后端开发" in text:
            vector[0] = 1.0
        elif any(value in text for value in ("业务日期", "昨天", "前天")):
            vector[1] = 1.0
        elif "中文" in text or "英文" in text:
            vector[2] = 1.0
        else:
            vector[3] = 1.0
        return vector


@pytest.fixture
def management_settings() -> Settings:
    return Settings(app_env="test", _env_file=None)


@pytest.fixture
def management_provider() -> ManagementEmbeddingProvider:
    return ManagementEmbeddingProvider()


@pytest.fixture
def manager(
    db_session: AsyncSession,
    management_settings: Settings,
    management_provider: ManagementEmbeddingProvider,
) -> MemoryManager:
    embedding = MemoryEmbeddingService(
        EmbeddingService(management_provider, batch_size=16, dimension=512),
        provider_name="local_qwen",
    )
    return MemoryManager(db_session, embedding, management_settings)


def management_command(
    content: str,
    *,
    request_id: str | None = None,
    user_id: str = "user-a",
    scope: MemoryScope = MemoryScope.USER,
    conversation_id=None,
    structured_data: dict | None = None,
    automatic: bool = False,
    correction: bool = False,
    confirmed: bool = False,
) -> MemoryManagementCommand:
    disposition = (
        ClassificationDisposition.SHORT_TERM
        if scope is MemoryScope.SESSION
        else ClassificationDisposition.LONG_TERM
    )
    return MemoryManagementCommand(
        save=MemorySaveCommand(
            user_id=user_id,
            conversation_id=conversation_id,
            decision=ClassificationDecision(
                content=content,
                memory_type=(
                    MemoryType.EPISODIC
                    if scope is MemoryScope.SESSION
                    else MemoryType.PREFERENCE
                ),
                memory_scope=scope,
                disposition=disposition,
                should_save=True,
                importance_score=0.9,
                confidence_score=0.98,
                requires_confirmation=False,
                expires_at=(
                    NOW + timedelta(hours=1)
                    if scope is MemoryScope.SESSION
                    else None
                ),
                policy_version="test-policy",
            ),
            source_type=MemorySourceType.CONVERSATION,
            source_reference={"request_id": request_id or str(uuid4())},
            structured_data=structured_data or {},
        ),
        request_id=request_id or str(uuid4()),
        actor_type=MemoryActorType.USER,
        automatic=automatic,
        correction=correction,
        confirmed=confirmed,
    )


def revision(content: str) -> MemoryRevision:
    return MemoryRevision(
        content=content,
        importance_score=0.9,
        confidence_score=0.99,
        source_type=MemorySourceType.MANUAL,
        source_reference={"request_id": str(uuid4())},
    )


async def test_insert_creates_active_memory_and_append_only_audit(
    manager: MemoryManager,
) -> None:
    result = await manager.save_candidate(management_command("用户偏好中文回答"))
    audit = await manager.list_audit(
        memory_id=result.record.memory_id, user_id="user-a"
    )

    assert result.action is MemoryWriteAction.INSERT
    assert result.record.status is MemoryStatus.ACTIVE
    assert [item.event_type for item in audit] == ["insert"]
    assert audit[0].event_data == {"type": "preference", "scope": "user"}
    assert "用户偏好中文回答" not in str(audit[0].event_data)


async def test_exact_duplicate_is_merged_without_second_embedding(
    manager: MemoryManager,
    management_provider: ManagementEmbeddingProvider,
) -> None:
    first = await manager.save_candidate(management_command("用户偏好中文回答"))
    management_provider.inputs.clear()
    second = await manager.save_candidate(
        management_command("  用户偏好中文回答  ")
    )

    assert second.action is MemoryWriteAction.MERGE
    assert second.record.memory_id == first.record.memory_id
    assert second.similarity == 1.0
    assert management_provider.inputs == []


async def test_semantic_duplicate_is_merged_not_inserted(
    db_session: AsyncSession, manager: MemoryManager
) -> None:
    first = await manager.save_candidate(
        management_command("用户喜欢使用 Python 开发后端")
    )
    second = await manager.save_candidate(
        management_command("用户的后端开发主要使用 Python")
    )

    assert second.action is MemoryWriteAction.MERGE
    assert second.related_memory_id == first.record.memory_id
    assert second.similarity == pytest.approx(1.0)
    assert await MemoryRepository(db_session).count_for_user("user-a") == 1


async def test_conflict_requires_confirmation_and_keeps_old_active(
    db_session: AsyncSession, manager: MemoryManager
) -> None:
    old = await manager.save_candidate(
        management_command(
            "默认业务日期为昨天", structured_data={"business_date": "yesterday"}
        )
    )
    conflict = await manager.save_candidate(
        management_command(
            "以后默认业务日期改为前天",
            structured_data={"business_date": "day_before_yesterday"},
            correction=True,
        )
    )

    assert conflict.action is MemoryWriteAction.CONFIRMATION_REQUIRED
    assert conflict.requires_confirmation is True
    assert conflict.related_memory_id == old.record.memory_id
    current = await MemoryRepository(db_session).get_for_user(
        old.record.memory_id, "user-a"
    )
    assert current.status == MemoryStatus.ACTIVE.value
    assert await MemoryRepository(db_session).count_for_user("user-a") == 1


async def test_confirmed_conflict_supersedes_and_preserves_history(
    db_session: AsyncSession, manager: MemoryManager
) -> None:
    old = await manager.save_candidate(
        management_command("默认业务日期为昨天")
    )
    new = await manager.save_candidate(
        management_command(
            "以后默认业务日期改为前天",
            correction=True,
            confirmed=True,
        )
    )

    assert new.action is MemoryWriteAction.SUPERSEDE
    assert new.record.supersedes_id == old.record.memory_id
    assert new.record.version == 2
    old_model = await db_session.get(Memory, old.record.memory_id)
    assert old_model.status == MemoryStatus.SUPERSEDED.value
    assert old_model.content == "默认业务日期为昨天"
    assert await MemoryRepository(db_session).count_for_user("user-a") == 1
    old_audit = await manager.list_audit(
        memory_id=old.record.memory_id, user_id="user-a"
    )
    assert [item.event_type for item in old_audit] == ["insert", "supersede"]


async def test_session_override_never_supersedes_long_term_preference(
    db_session: AsyncSession, manager: MemoryManager
) -> None:
    long_term = await manager.save_candidate(
        management_command("默认业务日期为昨天")
    )
    conversation_id = uuid4()
    temporary = await manager.save_candidate(
        management_command(
            "本次业务日期使用前天",
            scope=MemoryScope.SESSION,
            conversation_id=conversation_id,
            correction=True,
            confirmed=True,
        )
    )

    assert temporary.action is MemoryWriteAction.INSERT
    assert temporary.record.memory_scope is MemoryScope.SESSION
    current = await MemoryRepository(db_session).get_for_user(
        long_term.record.memory_id, "user-a"
    )
    assert current.status == MemoryStatus.ACTIVE.value


async def test_update_is_versioned_audited_and_embedding_failure_is_safe(
    db_session: AsyncSession,
    manager: MemoryManager,
    management_provider: ManagementEmbeddingProvider,
) -> None:
    created = await manager.save_candidate(management_command("用户偏好中文回答"))
    updated = await manager.update(
        memory_id=created.record.memory_id,
        user_id="user-a",
        expected_version=1,
        revision=revision("用户偏好简短中文回答"),
        request_id="update-1",
    )
    assert updated.action is MemoryWriteAction.UPDATE
    assert updated.record.version == 2

    management_provider.fail = True
    with pytest.raises(EmbeddingUnavailableError):
        await manager.update(
            memory_id=created.record.memory_id,
            user_id="user-a",
            expected_version=2,
            revision=revision("用户偏好英文回答"),
            request_id="update-2",
        )
    await db_session.rollback()
    current = await MemoryRepository(db_session).get_for_user(
        created.record.memory_id, "user-a"
    )
    assert current.content == "用户偏好简短中文回答"
    assert current.version == 2


async def test_delete_removes_vector_and_prevents_retrieval(
    db_session: AsyncSession,
    manager: MemoryManager,
    management_provider: ManagementEmbeddingProvider,
    management_settings: Settings,
) -> None:
    created = await manager.save_candidate(management_command("用户偏好中文回答"))
    deleted = await manager.delete(
        memory_id=created.record.memory_id,
        user_id="user-a",
        expected_version=1,
        request_id="delete-1",
    )
    raw = await db_session.get(Memory, created.record.memory_id)

    assert deleted.action is MemoryWriteAction.DELETE
    assert deleted.record.status is MemoryStatus.DELETED
    assert deleted.record.deleted_at is not None
    assert raw.embedding is None
    assert raw.search_vector is None

    embedding = MemoryEmbeddingService(
        EmbeddingService(management_provider, batch_size=8, dimension=512),
        provider_name="local_qwen",
    )
    response = await MemoryRetriever(
        db_session, embedding, management_settings
    ).retrieve(
        MemoryRetrievalQuery(
            user_id="user-a",
            query="中文",
            mode=MemoryRetrievalMode.HYBRID,
            minimum_relevance=0.1,
        ),
        now=NOW,
    )
    assert response.results == ()


async def test_clear_scope_is_user_and_conversation_isolated(
    db_session: AsyncSession, manager: MemoryManager
) -> None:
    conversation_a = uuid4()
    conversation_b = uuid4()
    await manager.save_candidate(
        management_command(
            "会话 A 临时信息",
            scope=MemoryScope.SESSION,
            conversation_id=conversation_a,
        )
    )
    await manager.save_candidate(
        management_command(
            "会话 B 临时信息",
            scope=MemoryScope.SESSION,
            conversation_id=conversation_b,
        )
    )
    await manager.save_candidate(management_command("长期偏好"))

    count = await manager.clear_scope(
        user_id="user-a",
        memory_scope=MemoryScope.SESSION,
        conversation_id=conversation_a,
        request_id="clear-a",
    )

    assert count == 1
    assert await MemoryRepository(db_session).count_for_user("user-a") == 2


async def test_user_setting_blocks_automatic_memory_and_can_disable_retrieval(
    db_session: AsyncSession,
    manager: MemoryManager,
    management_provider: ManagementEmbeddingProvider,
    management_settings: Settings,
) -> None:
    rejected = await manager.save_candidate(
        management_command("自动提取的中文偏好", automatic=True)
    )
    assert rejected.action is MemoryWriteAction.REJECTED
    assert rejected.reason_code == "automatic_memory_disabled"

    setting = await manager.get_user_setting("user-a")
    enabled = await manager.update_user_setting(
        user_id="user-a",
        update=MemoryUserSettingUpdate(
            expected_version=setting.version,
            memory_enabled=True,
            auto_extract_enabled=True,
            allowed_types=tuple(MemoryType),
            short_term_ttl_seconds=1_800,
            retrieval_top_k=5,
            context_token_budget=2_000,
        ),
    )
    inserted = await manager.save_candidate(
        management_command("自动提取的中文偏好", automatic=True)
    )
    assert inserted.action is MemoryWriteAction.INSERT

    await manager.update_user_setting(
        user_id="user-a",
        update=MemoryUserSettingUpdate(
            expected_version=enabled.version,
            memory_enabled=False,
            auto_extract_enabled=False,
            allowed_types=tuple(MemoryType),
            short_term_ttl_seconds=1_800,
            retrieval_top_k=5,
            context_token_budget=2_000,
        ),
    )
    embedding = MemoryEmbeddingService(
        EmbeddingService(management_provider, batch_size=8, dimension=512),
        provider_name="local_qwen",
    )
    response = await MemoryRetriever(
        db_session, embedding, management_settings
    ).retrieve(
        MemoryRetrievalQuery(user_id="user-a", query="中文"), now=NOW
    )
    assert response.results == ()
    assert response.semantic_status == "skipped"


async def test_user_cannot_update_delete_or_read_another_users_memory(
    manager: MemoryManager,
) -> None:
    created = await manager.save_candidate(
        management_command("用户 A 的偏好", user_id="user-a")
    )
    with pytest.raises(MemoryNotFoundError):
        await manager.get_memory(
            memory_id=created.record.memory_id, user_id="user-b"
        )
    with pytest.raises(MemoryNotFoundError):
        await manager.update(
            memory_id=created.record.memory_id,
            user_id="user-b",
            expected_version=1,
            revision=revision("越权更新"),
            request_id="forbidden-update",
        )
    with pytest.raises(MemoryNotFoundError):
        await manager.delete(
            memory_id=created.record.memory_id,
            user_id="user-b",
            expected_version=1,
            request_id="forbidden-delete",
        )


async def test_manual_expire_and_stale_setting_version(
    manager: MemoryManager,
) -> None:
    created = await manager.save_candidate(management_command("需要归档的偏好"))
    expired = await manager.expire(
        memory_id=created.record.memory_id,
        user_id="user-a",
        expected_version=1,
        request_id="expire-1",
    )
    assert expired.action is MemoryWriteAction.EXPIRE
    assert expired.record.status is MemoryStatus.EXPIRED

    setting = await manager.get_user_setting("user-a")
    with pytest.raises(StaleMemoryVersionError):
        await manager.update_user_setting(
            user_id="user-a",
            update=MemoryUserSettingUpdate(
                expected_version=setting.version + 1,
                memory_enabled=True,
                auto_extract_enabled=False,
                allowed_types=tuple(MemoryType),
                short_term_ttl_seconds=1_800,
                retrieval_top_k=5,
                context_token_budget=2_000,
            ),
        )
