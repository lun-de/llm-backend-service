from pathlib import Path

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.session import get_db_session
from app.embedding.service import EmbeddingService
from app.main import create_app


def make_app(session: AsyncSession, storage_root: Path, embedding_service: EmbeddingService):
    app = create_app(
        Settings(app_env="test", rag_storage_root=storage_root, rate_limit_enabled=False, _env_file=None)
    )
    app.state.embedding_service = embedding_service

    async def override_session():
        yield session

    app.dependency_overrides[get_db_session] = override_session
    return app


async def test_knowledge_base_and_document_api_flow(
    db_session: AsyncSession, tmp_path: Path, embedding_service: EmbeddingService
) -> None:
    app = make_app(db_session, tmp_path, embedding_service)
    transport = ASGITransport(app=app)
    headers = {"X-User-ID": "user-a"}
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        created_kb = await client.post(
            "/api/v1/knowledge-bases",
            headers=headers,
            json={"name": "产品手册", "description": "内部资料"},
        )
        kb_id = created_kb.json()["data"]["id"]
        uploaded = await client.post(
            f"/api/v1/knowledge-bases/{kb_id}/documents",
            headers=headers,
            files={"file": ("manual.md", b"# Manual\n\nInstall it.", "text/markdown")},
        )
        document_id = uploaded.json()["data"]["id"]
        listed = await client.get(
            f"/api/v1/knowledge-bases/{kb_id}/documents", headers=headers
        )
        detail = await client.get(f"/api/v1/documents/{document_id}", headers=headers)
        chunks = await client.get(
            f"/api/v1/documents/{document_id}/chunks", headers=headers
        )
        hidden = await client.get(
            f"/api/v1/documents/{document_id}", headers={"X-User-ID": "user-b"}
        )
        reprocessed = await client.post(
            f"/api/v1/documents/{document_id}/reprocess", headers=headers
        )
        deleted = await client.delete(f"/api/v1/documents/{document_id}", headers=headers)

    assert created_kb.status_code == 201
    assert created_kb.json()["data"]["embedding_dimension"] == 512
    assert uploaded.status_code == 201
    assert uploaded.json()["data"]["status"] == "ready"
    assert "storage_key" not in uploaded.json()["data"]
    assert listed.json()["data"]["items"][0]["id"] == document_id
    assert detail.status_code == 200
    assert chunks.status_code == 200
    assert chunks.json()["data"]["total"] == uploaded.json()["data"]["chunk_count"]
    assert chunks.json()["data"]["items"][0]["metadata"]["title"] == "Manual"
    assert hidden.status_code == 404
    assert reprocessed.json()["data"]["attempt_count"] == 2
    assert deleted.json()["data"]["deleted"] is True


async def test_upload_validation_duplicate_and_failure_contract(
    db_session: AsyncSession, tmp_path: Path, embedding_service: EmbeddingService
) -> None:
    app = make_app(db_session, tmp_path, embedding_service)
    transport = ASGITransport(app=app)
    headers = {"X-User-ID": "user-a"}
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        kb = await client.post("/api/v1/knowledge-bases", headers=headers, json={"name": "KB"})
        kb_id = kb.json()["data"]["id"]
        first = await client.post(
            f"/api/v1/knowledge-bases/{kb_id}/documents",
            headers=headers,
            files={"file": ("a.txt", b"same", "text/plain")},
        )
        duplicate = await client.post(
            f"/api/v1/knowledge-bases/{kb_id}/documents",
            headers=headers,
            files={"file": ("copy.txt", b"same", "text/plain")},
        )
        invalid = await client.post(
            f"/api/v1/knowledge-bases/{kb_id}/documents",
            headers=headers,
            files={"file": ("fake.pdf", b"not pdf", "application/pdf")},
        )
        failed = await client.post(
            f"/api/v1/knowledge-bases/{kb_id}/documents",
            headers=headers,
            files={"file": ("empty.txt", b" \n", "text/plain")},
        )
        failed_detail = await client.get(
            f"/api/v1/documents/{failed.json()['error']['details']['document_id']}",
            headers=headers,
        )

    assert first.status_code == 201
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "DOCUMENT_DUPLICATE"
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "DOCUMENT_CONTENT_INVALID"
    assert failed.status_code == 422
    assert failed.json()["error"]["code"] == "DOCUMENT_TEXT_EMPTY"
    assert failed_detail.json()["data"]["status"] == "failed"


async def test_delete_knowledge_base_removes_its_documents(
    db_session: AsyncSession, tmp_path: Path, embedding_service: EmbeddingService
) -> None:
    app = make_app(db_session, tmp_path, embedding_service)
    transport = ASGITransport(app=app)
    headers = {"X-User-ID": "user-a"}
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        kb = await client.post("/api/v1/knowledge-bases", headers=headers, json={"name": "KB"})
        kb_id = kb.json()["data"]["id"]
        document = await client.post(
            f"/api/v1/knowledge-bases/{kb_id}/documents",
            headers=headers,
            files={"file": ("a.txt", b"content", "text/plain")},
        )
        document_id = document.json()["data"]["id"]
        deleted = await client.delete(f"/api/v1/knowledge-bases/{kb_id}", headers=headers)
        missing_document = await client.get(f"/api/v1/documents/{document_id}", headers=headers)

    assert deleted.status_code == 200
    assert missing_document.status_code == 404


async def test_knowledge_base_accepts_frozen_chunk_configuration(
    db_session: AsyncSession, tmp_path: Path, embedding_service: EmbeddingService
) -> None:
    app = make_app(db_session, tmp_path, embedding_service)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/knowledge-bases",
            headers={"X-User-ID": "user-a"},
            json={
                "name": "Sliding KB",
                "chunk_strategy": "sliding_window",
                "chunk_size": 20,
                "chunk_overlap": 5,
            },
        )
    assert response.status_code == 201
    assert response.json()["data"]["chunk_strategy"] == "sliding_window"
    assert response.json()["data"]["chunk_size"] == 20
    assert response.json()["data"]["chunk_overlap"] == 5
