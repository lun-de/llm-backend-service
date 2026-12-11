from io import BytesIO
from pathlib import Path
from uuid import UUID

import pytest
from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.embedding.service import EmbeddingService
from app.embedding.base import BaseEmbeddingProvider
from app.embedding.exceptions import EmbeddingUnavailableError
from app.embedding.types import EmbeddingResponse
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.rag.services.document_ingestion_service import DocumentIngestionService
from app.rag.services.knowledge_base_service import KnowledgeBaseService


def settings(tmp_path: Path) -> Settings:
    return Settings(app_env="test", rag_storage_root=tmp_path, _env_file=None)


def text_upload(name: str, value: bytes) -> UploadFile:
    return UploadFile(filename=name, file=BytesIO(value), headers={"content-type": "text/plain"})


async def create_kb(session: AsyncSession, tmp_path: Path, user: str = "user-a"):
    service = KnowledgeBaseService(session, settings(tmp_path))
    return await service.create(owner_id=user, name="知识库", description="说明")


async def test_kb_crud_profile_and_user_isolation(db_session: AsyncSession, tmp_path: Path) -> None:
    service = KnowledgeBaseService(db_session, settings(tmp_path))
    created = await service.create(owner_id="user-a", name="  我的知识库 ", description="  desc ")
    assert created.embedding_model == "qwen3-embedding:0.6b"
    assert created.embedding_dimension == 512
    assert (await service.list(owner_id="user-b", limit=20, offset=0)).items == []
    with pytest.raises(AppError) as hidden:
        await service.get(knowledge_base_id=created.id, owner_id="user-b")
    assert hidden.value.status_code == 404
    with pytest.raises(AppError) as duplicate:
        await service.create(owner_id="user-a", name="我的知识库", description=None)
    assert duplicate.value.code == "KNOWLEDGE_BASE_NAME_CONFLICT"


async def test_document_upload_duplicate_reprocess_and_delete(
    db_session: AsyncSession, tmp_path: Path, embedding_service: EmbeddingService
) -> None:
    kb = await create_kb(db_session, tmp_path)
    service = DocumentIngestionService(db_session, settings(tmp_path), embedding_service)
    created = await service.upload(
        knowledge_base_id=kb.id, owner_id="user-a", upload=text_upload("a.txt", b"hello")
    )
    assert created.status == "ready"
    assert created.attempt_count == 1
    assert created.chunk_count == 1
    assert (await service.list_chunks(document_id=created.id, owner_id="user-a")).total == 1
    assert "storage_key" not in created.model_dump()
    assert (await service.list(
        knowledge_base_id=kb.id, owner_id="user-a", limit=20, offset=0
    )).items[0].id == created.id
    with pytest.raises(AppError) as duplicate:
        await service.upload(
            knowledge_base_id=kb.id, owner_id="user-a", upload=text_upload("copy.txt", b"hello")
        )
    assert duplicate.value.code == "DOCUMENT_DUPLICATE"
    retried = await service.reprocess(document_id=created.id, owner_id="user-a")
    assert retried.attempt_count == 2
    assert (await service.list_chunks(document_id=created.id, owner_id="user-a")).total == 1
    stored = await service.require_owned(created.id, "user-a")
    path = service.storage.path_for(stored.storage_key)
    assert path.exists()
    await service.delete(document_id=created.id, owner_id="user-a")
    assert not path.exists()
    assert (await db_session.execute(select(DocumentChunk))).scalars().all() == []
    with pytest.raises(AppError):
        await service.get(document_id=created.id, owner_id="user-a")


async def test_parse_failure_is_persisted_and_can_be_retried(
    db_session: AsyncSession, tmp_path: Path, embedding_service: EmbeddingService
) -> None:
    kb = await create_kb(db_session, tmp_path)
    service = DocumentIngestionService(db_session, settings(tmp_path), embedding_service)
    with pytest.raises(AppError) as failed:
        await service.upload(
            knowledge_base_id=kb.id,
            owner_id="user-a",
            upload=text_upload("empty.txt", b"  \n"),
        )
    assert failed.value.code == "DOCUMENT_TEXT_EMPTY"
    document_id = failed.value.details["document_id"]
    document = await service.get(document_id=UUID(document_id), owner_id="user-a")
    assert document.status == "failed"
    assert document.error_code == "DOCUMENT_TEXT_EMPTY"
    assert document.attempt_count == 1
    orm = (await db_session.execute(select(Document).where(Document.id == document.id))).scalar_one()
    service.storage.path_for(orm.storage_key).write_text("fixed", encoding="utf-8")
    retried = await service.reprocess(document_id=document.id, owner_id="user-a")
    assert retried.status == "ready"
    assert retried.error_code is None
    assert retried.attempt_count == 2


async def test_kb_delete_cleans_documents_and_files(
    db_session: AsyncSession, tmp_path: Path, embedding_service: EmbeddingService
) -> None:
    kb = await create_kb(db_session, tmp_path)
    documents = DocumentIngestionService(db_session, settings(tmp_path), embedding_service)
    created = await documents.upload(
        knowledge_base_id=kb.id, owner_id="user-a", upload=text_upload("a.txt", b"content")
    )
    orm = await documents.require_owned(created.id, "user-a")
    path = documents.storage.path_for(orm.storage_key)
    await KnowledgeBaseService(db_session, settings(tmp_path)).delete(
        knowledge_base_id=kb.id, owner_id="user-a"
    )
    assert not path.exists()
    assert (await db_session.execute(select(Document))).scalars().all() == []
    assert (await db_session.execute(select(DocumentChunk))).scalars().all() == []


async def test_failed_reprocess_preserves_previous_chunks(
    db_session: AsyncSession, tmp_path: Path, embedding_service: EmbeddingService
) -> None:
    kb = await create_kb(db_session, tmp_path)
    service = DocumentIngestionService(db_session, settings(tmp_path), embedding_service)
    created = await service.upload(
        knowledge_base_id=kb.id,
        owner_id="user-a",
        upload=text_upload("stable.txt", b"previous good content"),
    )
    original = await service.list_chunks(document_id=created.id, owner_id="user-a")
    document = await service.require_owned(created.id, "user-a")
    service.storage.path_for(document.storage_key).write_text("   ", encoding="utf-8")

    with pytest.raises(AppError) as failed:
        await service.reprocess(document_id=created.id, owner_id="user-a")

    assert failed.value.code == "DOCUMENT_TEXT_EMPTY"
    current = await service.get(document_id=created.id, owner_id="user-a")
    preserved = await service.list_chunks(document_id=created.id, owner_id="user-a")
    assert current.status == "failed"
    assert current.chunk_count == original.total
    assert [item.content for item in preserved.items] == [
        item.content for item in original.items
    ]


class FailingEmbeddingProvider(BaseEmbeddingProvider):
    async def embed(self, text: str) -> EmbeddingResponse:
        raise EmbeddingUnavailableError("embedding service unavailable")

    async def embed_batch(self, texts: list[str]) -> EmbeddingResponse:
        raise EmbeddingUnavailableError("embedding service unavailable")


async def test_failed_embedding_reprocess_preserves_previous_vectors(
    db_session: AsyncSession, tmp_path: Path, embedding_service: EmbeddingService
) -> None:
    kb = await create_kb(db_session, tmp_path)
    service = DocumentIngestionService(db_session, settings(tmp_path), embedding_service)
    created = await service.upload(
        knowledge_base_id=kb.id,
        owner_id="user-a",
        upload=text_upload("stable.txt", b"previous good content"),
    )
    before = (await db_session.execute(
        select(DocumentChunk).where(DocumentChunk.document_id == created.id)
    )).scalars().all()
    previous_vectors = [list(chunk.embedding) for chunk in before]

    service.embedding_service = EmbeddingService(
        FailingEmbeddingProvider(), batch_size=32, dimension=512
    )
    with pytest.raises(AppError) as failed:
        await service.reprocess(document_id=created.id, owner_id="user-a")

    assert failed.value.code == "EMBEDDING_UNAVAILABLE"
    current = await service.get(document_id=created.id, owner_id="user-a")
    after = (await db_session.execute(
        select(DocumentChunk).where(DocumentChunk.document_id == created.id)
    )).scalars().all()
    assert current.status == "failed"
    assert [list(chunk.embedding) for chunk in after] == previous_vectors
