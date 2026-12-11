"""知识库生命周期与删除时文件补偿事务。"""

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.models.knowledge_base import KnowledgeBase
from app.rag.storage import DocumentStorage
from app.repositories.document_chunk_repository import DocumentChunkRepository
from app.repositories.document_repository import DocumentRepository
from app.repositories.knowledge_base_repository import KnowledgeBaseRepository
from app.schemas.knowledge_base import KnowledgeBaseList, KnowledgeBaseView


class KnowledgeBaseService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.knowledge_bases = KnowledgeBaseRepository(session)
        self.documents = DocumentRepository(session)
        self.chunks = DocumentChunkRepository(session)
        self.storage = DocumentStorage(
            settings.rag_storage_root, max_bytes=settings.rag_max_document_bytes
        )

    async def require_owned(
        self, knowledge_base_id: UUID, owner_id: str, tenant_id: str = "dev-tenant", *, action: str = "read", permissions: frozenset[str] = frozenset()
    ) -> KnowledgeBase:
        admin = "knowledge_base:manage_acl" in permissions
        knowledge_base = await self.knowledge_bases.get_accessible(knowledge_base_id, owner_id, tenant_id, action=action, admin=admin)
        if knowledge_base is None:
            raise AppError("KNOWLEDGE_BASE_NOT_FOUND", "Knowledge base not found", status_code=404)
        return knowledge_base

    async def create(
        self,
        *,
        owner_id: str,
        name: str,
        description: str | None,
        chunk_strategy: str | None = None,
        chunk_size: int | None = None,
        chunk_overlap: int | None = None,
        tenant_id: str = "dev-tenant",
    ) -> KnowledgeBaseView:
        normalized_name = name.strip()
        normalized_description = description.strip() if description else None
        if not normalized_name:
            raise AppError("KNOWLEDGE_BASE_NAME_INVALID", "Knowledge base name cannot be blank")
        selected_strategy = chunk_strategy or self.settings.rag_default_chunk_strategy
        selected_size = (
            chunk_size if chunk_size is not None else self.settings.rag_default_chunk_size
        )
        selected_overlap = (
            chunk_overlap
            if chunk_overlap is not None
            else self.settings.rag_default_chunk_overlap
        )
        if selected_strategy not in {"fixed_size", "sliding_window", "paragraph"}:
            raise AppError("CHUNK_STRATEGY_UNSUPPORTED", "Unsupported chunk strategy")
        if selected_size <= 0 or selected_overlap < 0 or selected_overlap >= selected_size:
            raise AppError(
                "CHUNK_CONFIG_INVALID", "Chunk overlap must be smaller than chunk size"
            )
        try:
            item = await self.knowledge_bases.create(
                tenant_id=tenant_id,
                owner_id=owner_id,
                name=normalized_name,
                description=normalized_description or None,
                embedding_provider=self.settings.rag_embedding_provider,
                embedding_model=self.settings.rag_embedding_model,
                embedding_dimension=self.settings.rag_embedding_dimension,
                chunk_strategy=selected_strategy,
                chunk_size=selected_size,
                chunk_overlap=selected_overlap,
            )
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise AppError(
                "KNOWLEDGE_BASE_NAME_CONFLICT",
                "A knowledge base with this name already exists",
                status_code=409,
            ) from exc
        return KnowledgeBaseView.model_validate(item)

    async def list(
        self, *, owner_id: str, limit: int, offset: int, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> KnowledgeBaseList:
        admin = "knowledge_base:manage_acl" in permissions
        items = await self.knowledge_bases.list_accessible(owner_id, limit=limit, offset=offset, tenant_id=tenant_id, action="read", admin=admin)
        return KnowledgeBaseList(
            items=[KnowledgeBaseView.model_validate(item) for item in items],
            limit=limit,
            offset=offset,
        )

    async def get(
        self, *, knowledge_base_id: UUID, owner_id: str, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> KnowledgeBaseView:
        return KnowledgeBaseView.model_validate(
            await self.require_owned(knowledge_base_id, owner_id, tenant_id, action="read", permissions=permissions)
        )

    async def delete(
        self, *, knowledge_base_id: UUID, owner_id: str, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> None:
        await self.require_owned(knowledge_base_id, owner_id, tenant_id, action="manage", permissions=permissions)
        keys = await self.documents.storage_keys_for_knowledge_base(knowledge_base_id)
        moved = [(key, self.storage.move_to_trash(key)) for key in keys]
        try:
            await self.chunks.delete_for_knowledge_base(knowledge_base_id)
            await self.documents.delete_for_knowledge_base(knowledge_base_id)
            deleted = await self.knowledge_bases.delete_accessible(knowledge_base_id, owner_id, tenant_id, permissions=permissions)
            if not deleted:
                raise AppError("KNOWLEDGE_BASE_NOT_FOUND", "Knowledge base not found", status_code=404)
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            for key, trash in moved:
                self.storage.restore_from_trash(trash, key)
            raise
        for _, trash in moved:
            self.storage.purge_trash(trash)
        self.storage.remove_empty_directories()
