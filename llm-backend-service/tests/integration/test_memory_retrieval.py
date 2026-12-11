"""Phase 11.6 Memory Retrieval 权限、混合召回、排序和访问追踪测试。"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.embedding.base import BaseEmbeddingProvider
from app.embedding.exceptions import EmbeddingUnavailableError
from app.embedding.service import EmbeddingService
from app.embedding.types import EmbeddingResponse
from app.memory.classification import ClassificationDecision, ClassificationDisposition
from app.memory.core import MemoryScope, MemorySourceType, MemoryStatus, MemoryType
from app.memory.retrieval import (
    MemoryRankingPolicy,
    MemoryRetrievalMode,
    MemoryRetrievalQuery,
    MemoryRetriever,
)
from app.memory.retrieval.schemas import MemoryRecallCandidate
from app.memory.storage import MemoryEmbeddingService, MemorySaveCommand, MemoryStorageService
from app.repositories.memory_repository import MemoryRepository

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


class SemanticTestProvider(BaseEmbeddingProvider):
    """按关键词生成正交向量，测试无需伪装真实模型能力。"""

    def __init__(self) -> None:
        self.fail = False

    async def embed(self, text: str) -> EmbeddingResponse:
        return await self.embed_batch([text])

    async def embed_batch(self, texts: list[str]) -> EmbeddingResponse:
        if self.fail:
            raise EmbeddingUnavailableError("test embedding unavailable")
        vectors = [self._vector(text) for text in texts]
        return EmbeddingResponse(vectors, "semantic-test-model", 512, len(texts))

    @staticmethod
    def _vector(text: str) -> list[float]:
        vector = [0.0] * 512
        if "Python" in text or "python" in text:
            vector[0] = 1.0
        elif "中文" in text:
            vector[1] = 1.0
        elif "对账" in text:
            vector[2] = 1.0
        else:
            vector[3] = 1.0
        return vector


@pytest.fixture
def retrieval_settings() -> Settings:
    return Settings(app_env="test", _env_file=None)


@pytest.fixture
def semantic_provider() -> SemanticTestProvider:
    return SemanticTestProvider()


@pytest.fixture
def memory_services(
    db_session: AsyncSession,
    retrieval_settings: Settings,
    semantic_provider: SemanticTestProvider,
) -> tuple[MemoryStorageService, MemoryRetriever]:
    base = EmbeddingService(semantic_provider, batch_size=16, dimension=512)
    memory_embedding = MemoryEmbeddingService(base, provider_name="local_qwen")
    return (
        MemoryStorageService(db_session, memory_embedding),
        MemoryRetriever(db_session, memory_embedding, retrieval_settings),
    )


def save_command(
    content: str,
    *,
    user_id: str = "user-a",
    scope: MemoryScope = MemoryScope.USER,
    conversation_id=None,
    expires_at: datetime | None = None,
    importance: float = 0.8,
    confidence: float = 0.95,
) -> MemorySaveCommand:
    disposition = (
        ClassificationDisposition.SHORT_TERM
        if scope is MemoryScope.SESSION
        else ClassificationDisposition.LONG_TERM
    )
    return MemorySaveCommand(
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
            importance_score=importance,
            confidence_score=confidence,
            requires_confirmation=False,
            expires_at=expires_at,
            policy_version="test",
        ),
        source_type=MemorySourceType.CONVERSATION,
        source_reference={"request_id": str(uuid4())},
    )


async def test_keyword_retrieval_filters_user_status_and_expiration_in_sql(
    db_session: AsyncSession,
    memory_services: tuple[MemoryStorageService, MemoryRetriever],
) -> None:
    storage, retriever = memory_services
    visible = await storage.save(save_command("用户偏好中文回答"))
    await storage.save(save_command("用户偏好中文代码示例", user_id="user-b"))
    expired = await storage.save(
        save_command("用户以前偏好中文摘要", expires_at=NOW - timedelta(minutes=1))
    )
    deleted = await storage.save(save_command("用户删除的中文偏好"))
    await storage.delete(
        memory_id=deleted.record.memory_id,
        user_id="user-a",
        expected_version=1,
    )

    response = await retriever.retrieve(
        MemoryRetrievalQuery(
            user_id="user-a",
            query="中文",
            mode=MemoryRetrievalMode.KEYWORD,
            minimum_relevance=0.1,
        ),
        now=NOW,
    )

    assert [item.memory_id for item in response.results] == [visible.record.memory_id]
    assert response.keyword_candidate_count == 1
    assert response.semantic_status == "skipped"
    assert expired.record.memory_id not in {item.memory_id for item in response.results}
    stored = await MemoryRepository(db_session).get_for_user(
        visible.record.memory_id, "user-a"
    )
    assert stored.access_count == 1
    assert stored.last_accessed_at is not None
    audit = await retriever.audit.list_for_memory(
        memory_id=visible.record.memory_id, user_id="user-a"
    )
    assert audit[-1].event_type == "retrieve"
    assert "用户偏好中文回答" not in str(audit[-1].event_data)


async def test_session_scope_requires_matching_conversation(
    memory_services: tuple[MemoryStorageService, MemoryRetriever],
) -> None:
    storage, retriever = memory_services
    conversation_a = uuid4()
    conversation_b = uuid4()
    long_term = await storage.save(save_command("对账默认使用昨天"))
    session_a = await storage.save(
        save_command(
            "本次对账使用前天",
            scope=MemoryScope.SESSION,
            conversation_id=conversation_a,
            expires_at=NOW + timedelta(hours=1),
        )
    )
    await storage.save(
        save_command(
            "另一会话对账使用今天",
            scope=MemoryScope.SESSION,
            conversation_id=conversation_b,
            expires_at=NOW + timedelta(hours=1),
        )
    )

    response = await retriever.retrieve(
        MemoryRetrievalQuery(
            user_id="user-a",
            query="对账",
            conversation_id=conversation_a,
            scopes=(MemoryScope.USER, MemoryScope.SESSION),
            mode=MemoryRetrievalMode.KEYWORD,
            minimum_relevance=0.1,
        ),
        now=NOW,
    )

    assert {item.memory_id for item in response.results} == {
        long_term.record.memory_id,
        session_a.record.memory_id,
    }


async def test_semantic_retrieval_uses_vector_and_minimum_threshold(
    memory_services: tuple[MemoryStorageService, MemoryRetriever],
) -> None:
    storage, retriever = memory_services
    python_memory = await storage.save(save_command("后端主要使用 Python 开发"))
    await storage.save(save_command("用户偏好中文回答"))

    response = await retriever.retrieve(
        MemoryRetrievalQuery(
            user_id="user-a",
            query="python 技术栈",
            mode=MemoryRetrievalMode.SEMANTIC,
            minimum_relevance=0.5,
        ),
        now=NOW,
    )

    assert [item.memory_id for item in response.results] == [
        python_memory.record.memory_id
    ]
    assert response.semantic_candidate_count == 2
    assert response.semantic_status == "applied"
    assert response.query_model == "semantic-test-model"


async def test_hybrid_merges_channels_without_duplicate_results(
    memory_services: tuple[MemoryStorageService, MemoryRetriever],
) -> None:
    storage, retriever = memory_services
    both = await storage.save(save_command("Python 是默认后端语言"))
    await storage.save(save_command("用户偏好中文回答"))

    response = await retriever.retrieve(
        MemoryRetrievalQuery(
            user_id="user-a",
            query="Python",
            mode=MemoryRetrievalMode.HYBRID,
            minimum_relevance=0.1,
        ),
        now=NOW,
    )

    assert response.results[0].memory_id == both.record.memory_id
    assert len({item.memory_id for item in response.results}) == len(response.results)
    selected = response.results[0]
    assert selected.keyword_score == 1.0
    assert selected.semantic_score == pytest.approx(1.0)
    assert set(selected.ranking_factors) == {
        "semantic",
        "keyword",
        "importance",
        "confidence",
        "recency",
        "access",
    }


async def test_hybrid_explicitly_falls_back_when_embedding_unavailable(
    memory_services: tuple[MemoryStorageService, MemoryRetriever],
    semantic_provider: SemanticTestProvider,
) -> None:
    storage, retriever = memory_services
    stored = await storage.save(save_command("用户偏好中文回答"))
    semantic_provider.fail = True

    response = await retriever.retrieve(
        MemoryRetrievalQuery(
            user_id="user-a",
            query="中文",
            mode=MemoryRetrievalMode.HYBRID,
            minimum_relevance=0.1,
        ),
        now=NOW,
    )

    assert response.semantic_status == "unavailable"
    assert response.query_model is None
    assert [item.memory_id for item in response.results] == [stored.record.memory_id]


async def test_semantic_only_does_not_hide_embedding_failure(
    memory_services: tuple[MemoryStorageService, MemoryRetriever],
    semantic_provider: SemanticTestProvider,
) -> None:
    storage, retriever = memory_services
    await storage.save(save_command("用户偏好中文回答"))
    semantic_provider.fail = True

    with pytest.raises(EmbeddingUnavailableError):
        await retriever.retrieve(
            MemoryRetrievalQuery(
                user_id="user-a",
                query="中文",
                mode=MemoryRetrievalMode.SEMANTIC,
            ),
            now=NOW,
        )


async def test_top_k_and_deployment_maximum_are_enforced(
    memory_services: tuple[MemoryStorageService, MemoryRetriever],
) -> None:
    storage, retriever = memory_services
    for index in range(3):
        await storage.save(save_command(f"中文偏好 {index}"))
    response = await retriever.retrieve(
        MemoryRetrievalQuery(
            user_id="user-a",
            query="中文",
            mode=MemoryRetrievalMode.KEYWORD,
            top_k=2,
            minimum_relevance=0.1,
        ),
        now=NOW,
    )
    assert len(response.results) == 2

    with pytest.raises(ValueError, match="maximum"):
        await retriever.retrieve(
            MemoryRetrievalQuery(
                user_id="user-a",
                query="中文",
                mode=MemoryRetrievalMode.KEYWORD,
                top_k=51,
            ),
            now=NOW,
        )


async def test_query_uses_deployment_defaults_when_not_explicit(
    db_session: AsyncSession,
    semantic_provider: SemanticTestProvider,
) -> None:
    settings = Settings(
        app_env="test",
        memory_retrieval_default_top_k=1,
        memory_retrieval_minimum_relevance=0.9,
        _env_file=None,
    )
    embedding = MemoryEmbeddingService(
        EmbeddingService(semantic_provider, batch_size=8, dimension=512),
        provider_name="local_qwen",
    )
    storage = MemoryStorageService(db_session, embedding)
    retriever = MemoryRetriever(db_session, embedding, settings)
    await storage.save(save_command("中文偏好一"))
    await storage.save(save_command("中文偏好二"))

    response = await retriever.retrieve(
        MemoryRetrievalQuery(
            user_id="user-a",
            query="中文",
            mode=MemoryRetrievalMode.KEYWORD,
        ),
        now=NOW,
    )

    # 关键词完全命中，但综合相关性低于部署阈值 0.9，因此不会返回。
    assert response.results == ()


def test_query_requires_conversation_for_session_scope() -> None:
    with pytest.raises(ValidationError, match="conversation_id"):
        MemoryRetrievalQuery(
            user_id="user-a",
            query="test",
            scopes=(MemoryScope.SESSION,),
        )


def test_ranking_normalizes_factors_and_applies_time_decay() -> None:
    policy = MemoryRankingPolicy()
    common = {
        "content": "用户偏好中文",
        "memory_type": MemoryType.PREFERENCE,
        "memory_scope": MemoryScope.USER,
        "confidence_score": 0.9,
        "importance_score": 0.8,
        "source_reference": {"request_id": "test"},
        "last_accessed_at": None,
        "access_count": 0,
        "keyword_score": 0.5,
        "semantic_score": 0.8,
    }
    recent = MemoryRecallCandidate(
        memory_id=uuid4(), updated_at=NOW, **common
    )
    old = MemoryRecallCandidate(
        memory_id=uuid4(), updated_at=NOW - timedelta(days=60), **common
    )

    recent_score, factors = policy.score(recent, now=NOW)
    old_score, _ = policy.score(old, now=NOW)

    assert recent_score > old_score
    assert all(0 <= value <= 1 for value in factors.values())
    assert factors["semantic"] == 0.8


def test_settings_reject_invalid_retrieval_configuration() -> None:
    with pytest.raises(ValidationError, match="DEFAULT_TOP_K"):
        Settings(
            app_env="test",
            memory_retrieval_default_top_k=10,
            memory_retrieval_max_top_k=5,
            _env_file=None,
        )
    with pytest.raises(ValidationError, match="weight"):
        Settings(
            app_env="test",
            memory_retrieval_semantic_weight=0,
            memory_retrieval_keyword_weight=0,
            memory_retrieval_importance_weight=0,
            memory_retrieval_confidence_weight=0,
            memory_retrieval_recency_weight=0,
            memory_retrieval_access_weight=0,
            _env_file=None,
        )
