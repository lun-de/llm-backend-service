"""同步编排上传、解析、失败记录、重试与删除。"""

import asyncio
from datetime import UTC, datetime
from uuid import UUID

from fastapi import UploadFile
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.embedding.exceptions import EmbeddingError
from app.embedding.factory import build_embedding_service
from app.embedding.service import EmbeddingService
from app.models.document import Document
from app.rag.chunking.service import ChunkService
from app.rag.parsers.factory import DocumentParserFactory
from app.rag.storage import DocumentStorage
from app.rag.types import ChunkConfig
from app.repositories.document_chunk_repository import DocumentChunkRepository
from app.repositories.document_repository import DocumentRepository
from app.repositories.knowledge_base_repository import KnowledgeBaseRepository
from app.schemas.document import DocumentList, DocumentView
from app.schemas.document_chunk import DocumentChunkList, DocumentChunkView
from app.security.prompt import ContentTrustLevel, PromptInjectionDetector, UntrustedContent


class DocumentIngestionService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        embedding_service: EmbeddingService | None = None,
    ) -> None:
        self.session = session
        self.knowledge_bases = KnowledgeBaseRepository(session)
        self.documents = DocumentRepository(session)
        self.chunks = DocumentChunkRepository(session)
        self.storage = DocumentStorage(
            settings.rag_storage_root, max_bytes=settings.rag_max_document_bytes
        )
        self.parsers = DocumentParserFactory()
        self.chunk_service = ChunkService()
        self.embedding_service = embedding_service or build_embedding_service(settings)
        self.prompt_detector = PromptInjectionDetector()

    async def _require_knowledge_base(
        self, knowledge_base_id: UUID, owner_id: str, tenant_id: str = "dev-tenant", *, action: str = "read", permissions: frozenset[str] = frozenset()
    ) -> None:
        if await self.knowledge_bases.get_accessible(knowledge_base_id, owner_id, tenant_id, action=action, admin="knowledge_base:manage_acl" in permissions) is None:
            raise AppError("KNOWLEDGE_BASE_NOT_FOUND", "Knowledge base not found", status_code=404)

    async def require_owned(
        self, document_id: UUID, owner_id: str, tenant_id: str = "dev-tenant", *, action: str = "read", permissions: frozenset[str] = frozenset()
    ) -> Document:
        document = await self.documents.get_for_owner(document_id, owner_id, tenant_id)
        if document is None:
            candidate = await self.session.get(Document, document_id)
            if candidate is not None and await self.knowledge_bases.get_accessible(candidate.knowledge_base_id, owner_id, tenant_id, action=action, admin="knowledge_base:manage_acl" in permissions):
                document = candidate
        if document is None:
            raise AppError("DOCUMENT_NOT_FOUND", "Document not found", status_code=404)
        return document

    async def upload(
        self, *, knowledge_base_id: UUID, owner_id: str, upload: UploadFile,
        tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> DocumentView:
        await self._require_knowledge_base(knowledge_base_id, owner_id, tenant_id, action="write", permissions=permissions)
        stored = await self.storage.save_upload(upload)
        if await self.documents.find_duplicate(knowledge_base_id, stored.file_hash):
            self.storage.delete_file(stored.storage_key)
            raise AppError("DOCUMENT_DUPLICATE", "Document already exists in this knowledge base", status_code=409)
        try:
            document = await self.documents.create(
                tenant_id=tenant_id,
                knowledge_base_id=knowledge_base_id,
                filename=stored.filename,
                file_type=stored.file_type,
                mime_type=stored.mime_type,
                file_size=stored.file_size,
                file_hash=stored.file_hash,
                storage_key=stored.storage_key,
                status="pending",
                attempt_count=0,
                chunk_count=0,
            )
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            self.storage.delete_file(stored.storage_key)
            raise AppError("DOCUMENT_DUPLICATE", "Document already exists in this knowledge base", status_code=409) from exc
        return await self._parse_and_record(
            document, owner_id=owner_id, tenant_id=tenant_id, permissions=permissions
        )

    async def _parse_and_record(
        self, document: Document, *, owner_id: str, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> DocumentView:
        # rollback 会使 ORM 对象过期，提前保存主键供失败补偿查询使用。
        document_id = document.id
        document.status = "processing"
        document.error_code = None
        document.error_message = None
        document.attempt_count += 1
        await self.session.commit()
        try:
            parser = self.parsers.get(document.file_type)
            content = await parser.parse(
                self.storage.path_for(document.storage_key), filename=document.filename
            )
            knowledge_base = await self.knowledge_bases.get_accessible(document.knowledge_base_id, owner_id, tenant_id, action="write", admin="knowledge_base:manage_acl" in permissions)
            if knowledge_base is None:
                raise AppError("KNOWLEDGE_BASE_NOT_FOUND", "Knowledge base not found", status_code=404)
            config = ChunkConfig(
                strategy=knowledge_base.chunk_strategy,
                chunk_size=knowledge_base.chunk_size,
                chunk_overlap=knowledge_base.chunk_overlap,
            )
            drafts = await asyncio.to_thread(self.chunk_service.split, content, config)
            risky = [
                self.prompt_detector.detect(
                    UntrustedContent.wrap(
                        draft.content,
                        trust_level=ContentTrustLevel.RETRIEVED_UNTRUSTED,
                        source_type="document_upload",
                        source_id=str(document.id),
                    )
                )
                for draft in drafts
            ]
            if any(result.should_block for result in risky):
                raise AppError(
                    "DOCUMENT_SECURITY_BLOCKED",
                    "Document contains unsafe instruction-like content",
                    status_code=422,
                )
            # 上游模型 I/O 不持有数据库写事务。只有整批向量通过校验后才原子替换。
            embedded = await self.embedding_service.embed_texts(
                [draft.content for draft in drafts]
            )
            await self.chunks.replace_for_document(
                document_id=document.id,
                knowledge_base_id=document.knowledge_base_id,
                drafts=drafts,
                embeddings=embedded.vectors,
                tenant_id=tenant_id,
            )
            document.status = "ready"
            document.security_status = "safe"
            document.security_metadata = {
                "prompt_scan": "passed", "scan_version": "phase14-v1"
            }
            document.chunk_count = len(drafts)
            document.processed_at = datetime.now(UTC)
            await self.session.commit()
            await self.session.refresh(document)
            return DocumentView.model_validate(document)
        except Exception as exc:
            await self.session.rollback()
            current = await self.require_owned(document_id, owner_id, tenant_id, action="read", permissions=permissions)
            if isinstance(exc, AppError):
                error = exc
            elif isinstance(exc, EmbeddingError):
                error = AppError(exc.code, str(exc) or "Document embedding failed")
            else:
                error = AppError("DOCUMENT_PROCESSING_FAILED", "Document could not be processed")
            current.status = "failed"
            current.error_code = error.code
            current.error_message = error.message[:1000]
            current.processed_at = datetime.now(UTC)
            await self.session.commit()
            raise AppError(
                error.code,
                error.message,
                status_code=422,
                details={"document_id": str(current.id)},
            ) from exc

    async def list(
        self, *, knowledge_base_id: UUID, owner_id: str, limit: int, offset: int,
        tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> DocumentList:
        await self._require_knowledge_base(knowledge_base_id, owner_id, tenant_id, action="read", permissions=permissions)
        items = await self.documents.list_for_knowledge_base(
            knowledge_base_id, limit=limit, offset=offset
        )
        return DocumentList(
            items=[DocumentView.model_validate(item) for item in items], limit=limit, offset=offset
        )

    async def get(
        self, *, document_id: UUID, owner_id: str, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> DocumentView:
        return DocumentView.model_validate(
            await self.require_owned(document_id, owner_id, tenant_id, action="read", permissions=permissions)
        )

    async def list_chunks(
        self, *, document_id: UUID, owner_id: str, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> DocumentChunkList:
        await self.require_owned(document_id, owner_id, tenant_id, action="read", permissions=permissions)
        chunks = await self.chunks.list_for_document(document_id)
        return DocumentChunkList(
            items=[DocumentChunkView.model_validate(chunk) for chunk in chunks],
            total=len(chunks),
        )

    async def reprocess(
        self, *, document_id: UUID, owner_id: str, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> DocumentView:
        document = await self.require_owned(document_id, owner_id, tenant_id, action="write", permissions=permissions)
        if document.status == "processing":
            raise AppError("DOCUMENT_PROCESSING", "Document is already being processed", status_code=409)
        if not self.storage.path_for(document.storage_key).is_file():
            raise AppError("DOCUMENT_FILE_MISSING", "Stored document file is missing", status_code=409)
        return await self._parse_and_record(document, owner_id=owner_id, tenant_id=tenant_id, permissions=permissions)

    async def delete(
        self, *, document_id: UUID, owner_id: str, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> None:
        document = await self.require_owned(document_id, owner_id, tenant_id, action="write", permissions=permissions)
        trash = self.storage.move_to_trash(document.storage_key)
        try:
            await self.chunks.delete_for_document(document_id)
            if not await self.documents.delete_for_owner(document_id, owner_id, tenant_id):
                raise AppError("DOCUMENT_NOT_FOUND", "Document not found", status_code=404)
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            self.storage.restore_from_trash(trash, document.storage_key)
            raise
        self.storage.purge_trash(trash)
        self.storage.remove_empty_directories()
