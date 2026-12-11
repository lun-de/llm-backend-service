"""Phase 14.7 RAG 租户与恶意内容安全测试。"""

from uuid import uuid4

from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.knowledge_base import KnowledgeBase
from app.rag.vector_store.base import VectorSearchFilter
from app.rag.vector_store.pgvector import PgVectorStore


def test_vector_statement_contains_trusted_tenant_and_security_filter() -> None:
    statement = PgVectorStore.build_search_statement(
        knowledge_base_id=uuid4(), query_vector=[0.0] * 512, limit=5,
        filters=VectorSearchFilter(tenant_id="tenant-a"),
    )
    rendered = str(statement)
    assert "document_chunk.tenant_id" in rendered
    assert "document.tenant_id" in rendered
    assert "document.security_status" in rendered


async def test_knowledge_base_repository_hides_cross_tenant_resource(db_session) -> None:
    from app.repositories.knowledge_base_repository import KnowledgeBaseRepository

    item = KnowledgeBase(
        tenant_id="tenant-a", owner_id="same-user", name="private", description=None,
        embedding_provider="local_qwen", embedding_model="qwen3-embedding:0.6b",
        embedding_dimension=512, chunk_strategy="fixed_size", chunk_size=800,
        chunk_overlap=120,
    )
    db_session.add(item)
    await db_session.commit()
    repository = KnowledgeBaseRepository(db_session)
    assert await repository.get_for_owner(item.id, "same-user", "tenant-a") is not None
    assert await repository.get_for_owner(item.id, "same-user", "tenant-b") is None
