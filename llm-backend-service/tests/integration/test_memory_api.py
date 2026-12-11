"""Phase 11.9 Memory API、权限、安全和生命周期集成测试。"""

import asyncio

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1.memories import get_memory_service
from app.core.config import Settings
from app.embedding.service import EmbeddingService
from app.main import create_app
from app.memory.extraction import ExtractionResult
from app.memory.management import MemoryManager
from app.memory.retrieval import MemoryRetriever
from app.memory.storage import MemoryEmbeddingService
from app.memory.classification import ClassificationDecision, ClassificationDisposition
from app.memory.core import MemoryScope, MemorySourceReference, MemorySourceType, MemoryType
from app.memory.management import MemoryActorType, MemoryManagementCommand
from app.memory.storage import MemorySaveCommand
from app.models.conversation import Conversation
from app.services.memory_service import MemoryService
from app.services.memory_extraction_service import MemoryExtractionService


class EmptyExtractor:
    async def extract(self, request):
        return ExtractionResult(conversation_id=request.conversation_id, candidates=())


def make_app(
    session: AsyncSession,
    embedding_service: EmbeddingService,
):
    settings = Settings(
        app_env="test",
        metrics_enabled=False,
        rate_limit_enabled=False,
        _env_file=None,
    )
    memory_embedding = MemoryEmbeddingService(
        embedding_service, provider_name="stub"
    )
    manager = MemoryManager(session, memory_embedding, settings)
    retriever = MemoryRetriever(session, memory_embedding, settings)
    extraction = MemoryExtractionService(
        session=session,
        extractor=EmptyExtractor(),
        settings=settings,
    )
    service = MemoryService(
        session=session,
        settings=settings,
        manager=manager,
        retriever=retriever,
        extraction=extraction,
    )
    app = create_app(settings)
    app.dependency_overrides[get_memory_service] = lambda: service
    return app


async def test_memory_api_crud_search_delete_and_user_isolation(
    db_session: AsyncSession,
    embedding_service: EmbeddingService,
) -> None:
    app = make_app(db_session, embedding_service)
    transport = ASGITransport(app=app)
    headers_a = {"X-User-ID": "user-a", "X-Request-ID": "memory-api"}
    headers_b = {"X-User-ID": "user-b"}

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/api/v1/memories",
            headers=headers_a,
            json={
                "memory_type": "preference",
                "memory_scope": "user",
                "content": "查询订单时默认使用昨天作为业务日期",
                "summary": "订单日期偏好",
            },
        )
        memory = created.json()["data"]["record"]
        memory_id = memory["memory_id"]

        own = await client.get(f"/api/v1/memories/{memory_id}", headers=headers_a)
        hidden = await client.get(f"/api/v1/memories/{memory_id}", headers=headers_b)
        forbidden_patch = await client.patch(
            f"/api/v1/memories/{memory_id}",
            headers=headers_b,
            json={"expected_version": 1, "content": "越权修改"},
        )
        updated = await client.patch(
            f"/api/v1/memories/{memory_id}",
            headers=headers_a,
            json={"expected_version": 1, "summary": "更新后的偏好"},
        )
        searched = await client.post(
            "/api/v1/memories/search",
            headers=headers_a,
            json={"query": "默认使用昨天", "mode": "keyword"},
        )
        deleted = await client.request(
            "DELETE",
            f"/api/v1/memories/{memory_id}",
            headers=headers_a,
            json={"expected_version": 2},
        )
        after_delete = await client.post(
            "/api/v1/memories/search",
            headers=headers_a,
            json={"query": "默认使用昨天", "mode": "hybrid"},
        )

    assert created.status_code == 201
    assert own.status_code == 200
    assert hidden.status_code == 404
    assert forbidden_patch.status_code == 404
    assert updated.status_code == 200
    assert updated.json()["data"]["record"]["version"] == 2
    assert [item["memory_id"] for item in searched.json()["data"]["results"]] == [memory_id]
    assert deleted.status_code == 200
    assert deleted.json()["data"]["record"]["status"] == "deleted"
    assert after_delete.json()["data"]["results"] == []


async def test_memory_api_session_isolation_settings_clear_and_audit(
    db_session: AsyncSession,
    embedding_service: EmbeddingService,
) -> None:
    first = Conversation(user_id="user-a", title="A1")
    second = Conversation(user_id="user-a", title="A2")
    foreign = Conversation(user_id="user-b", title="B1")
    db_session.add_all((first, second, foreign))
    await db_session.flush()
    first_id, second_id, foreign_id = first.id, second.id, foreign.id
    await db_session.commit()
    app = make_app(db_session, embedding_service)
    transport = ASGITransport(app=app)
    headers = {"X-User-ID": "user-a"}

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        setting = await client.get("/api/v1/memories/settings", headers=headers)
        setting_data = setting.json()["data"]
        changed = await client.post(
            "/api/v1/memories/settings",
            headers=headers,
            json={
                "expected_version": setting_data["version"],
                "memory_enabled": True,
                "auto_extract_enabled": True,
                "allowed_types": setting_data["allowed_types"],
                "short_term_ttl_seconds": setting_data["short_term_ttl_seconds"],
                "retrieval_top_k": setting_data["retrieval_top_k"],
                "context_token_budget": setting_data["context_token_budget"],
            },
        )
        created = await client.post(
            "/api/v1/memories",
            headers=headers,
            json={
                "conversation_id": str(first_id),
                "memory_type": "episodic",
                "memory_scope": "session",
                "content": "本次对账批次使用前天",
            },
        )
        memory_id = created.json()["data"]["record"]["memory_id"]
        same_session = await client.post(
            "/api/v1/memories/search",
            headers=headers,
            json={
                "query": "对账批次使用前天",
                "mode": "keyword",
                "scopes": ["session"],
                "conversation_id": str(first_id),
            },
        )
        other_session = await client.post(
            "/api/v1/memories/search",
            headers=headers,
            json={
                "query": "对账批次使用前天",
                "mode": "keyword",
                "scopes": ["session"],
                "conversation_id": str(second_id),
            },
        )
        foreign_session = await client.post(
            "/api/v1/memories/search",
            headers=headers,
            json={
                "query": "对账批次",
                "mode": "keyword",
                "scopes": ["session"],
                "conversation_id": str(foreign_id),
            },
        )
        audit = await client.get(
            f"/api/v1/memories/{memory_id}/audit", headers=headers
        )
        cleared = await client.post(
            "/api/v1/memories/clear",
            headers=headers,
            json={"memory_scope": "session", "conversation_id": str(first_id)},
        )

    assert changed.status_code == 200
    assert changed.json()["data"]["auto_extract_enabled"] is True
    assert len(same_session.json()["data"]["results"]) == 1
    assert other_session.json()["data"]["results"] == []
    assert foreign_session.status_code == 404
    assert audit.status_code == 200
    assert {item["event_type"] for item in audit.json()["data"]} >= {"insert", "retrieve"}
    assert cleared.json()["data"]["cleared_count"] == 1


async def test_memory_api_rejects_sensitive_manual_memory_and_unowned_extract(
    db_session: AsyncSession,
    embedding_service: EmbeddingService,
) -> None:
    conversation = Conversation(user_id="user-b", title="private")
    db_session.add(conversation)
    await db_session.flush()
    conversation_id = conversation.id
    await db_session.commit()
    app = make_app(db_session, embedding_service)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        sensitive = await client.post(
            "/api/v1/memories",
            headers={"X-User-ID": "user-a"},
            json={
                "memory_type": "semantic",
                "memory_scope": "user",
                "content": "我的 password=super-secret-value",
            },
        )
        extract = await client.post(
            "/api/v1/memories/extract",
            headers={"X-User-ID": "user-a"},
            json={"conversation_id": str(conversation_id)},
        )

    assert sensitive.status_code == 400
    assert sensitive.json()["error"]["code"] == "MEMORY_SENSITIVE_BLOCKED"
    assert extract.status_code == 404
    assert extract.json()["error"]["code"] == "CONVERSATION_NOT_FOUND"


async def test_concurrent_users_only_list_their_own_memories(
    db_session: AsyncSession,
    embedding_service: EmbeddingService,
) -> None:
    settings = Settings(app_env="test", _env_file=None)
    embedding = MemoryEmbeddingService(embedding_service, provider_name="stub")
    seed = MemoryManager(db_session, embedding, settings)

    async def save(user_id: str, content: str):
        decision = ClassificationDecision(
            content=content,
            memory_type=MemoryType.PREFERENCE,
            memory_scope=MemoryScope.USER,
            disposition=ClassificationDisposition.LONG_TERM,
            should_save=True,
            importance_score=0.9,
            confidence_score=0.95,
            requires_confirmation=False,
            reason_codes=("concurrency_test",),
            policy_version="test",
        )
        await seed.save_candidate(
            MemoryManagementCommand(
                save=MemorySaveCommand(
                    user_id=user_id,
                    decision=decision,
                    source_type=MemorySourceType.MANUAL,
                    source_reference=MemorySourceReference(request_id=f"seed-{user_id}"),
                ),
                request_id=f"seed-{user_id}",
                actor_type=MemoryActorType.USER,
                automatic=False,
            )
        )

    await save("concurrent-a", "用户 A 默认中文")
    await save("concurrent-b", "用户 B 默认英文")
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)

    async def list_for(user_id: str):
        async with factory() as session:
            manager = MemoryManager(session, embedding, settings)
            return await manager.list_memories(user_id=user_id, limit=20)

    items_a, items_b = await asyncio.gather(
        list_for("concurrent-a"), list_for("concurrent-b")
    )

    assert [item.user_id for item in items_a] == ["concurrent-a"]
    assert [item.user_id for item in items_b] == ["concurrent-b"]
    assert "用户 B" not in items_a[0].content
    assert "用户 A" not in items_b[0].content
