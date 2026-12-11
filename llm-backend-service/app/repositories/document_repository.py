"""Document 数据访问；通过 Knowledge Base join 实施所有权隔离。"""

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase


class DocumentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, **values: object) -> Document:
        document = Document(**values)
        self.session.add(document)
        await self.session.flush()
        await self.session.refresh(document)
        return document

    async def get_for_owner(
        self, document_id: UUID, owner_id: str, tenant_id: str = "dev-tenant"
    ) -> Document | None:
        result = await self.session.execute(
            select(Document)
            .join(KnowledgeBase, KnowledgeBase.id == Document.knowledge_base_id)
            .where(
                Document.id == document_id,
                Document.tenant_id == tenant_id,
                KnowledgeBase.owner_id == owner_id,
                KnowledgeBase.tenant_id == tenant_id,
            )
        )
        return result.scalar_one_or_none()

    async def find_duplicate(self, knowledge_base_id: UUID, file_hash: str) -> Document | None:
        result = await self.session.execute(
            select(Document).where(
                Document.knowledge_base_id == knowledge_base_id, Document.file_hash == file_hash
            )
        )
        return result.scalar_one_or_none()

    async def list_for_knowledge_base(
        self, knowledge_base_id: UUID, *, limit: int, offset: int
    ) -> list[Document]:
        result = await self.session.execute(
            select(Document)
            .where(Document.knowledge_base_id == knowledge_base_id)
            .order_by(Document.created_at.desc(), Document.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars())

    async def storage_keys_for_knowledge_base(self, knowledge_base_id: UUID) -> list[str]:
        result = await self.session.execute(
            select(Document.storage_key).where(Document.knowledge_base_id == knowledge_base_id)
        )
        return list(result.scalars())

    async def delete_for_owner(
        self, document_id: UUID, owner_id: str, tenant_id: str = "dev-tenant"
    ) -> bool:
        owned = await self.get_for_owner(document_id, owner_id, tenant_id)
        if owned is None:
            return False
        result = await self.session.execute(delete(Document).where(Document.id == document_id))
        return bool(result.rowcount)

    async def delete_for_knowledge_base(self, knowledge_base_id: UUID) -> None:
        """显式清理使 SQLite 测试与 PostgreSQL ON DELETE CASCADE 行为一致。"""
        await self.session.execute(
            delete(Document).where(Document.knowledge_base_id == knowledge_base_id)
        )
