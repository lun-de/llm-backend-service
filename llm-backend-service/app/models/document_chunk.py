"""包含固定 512 维向量的文档 Chunk。"""

import uuid
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, Integer, JSON, String, Text, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from pgvector.sqlalchemy import Vector

from app.db.base import Base, TimestampMixin


class DocumentChunk(TimestampMixin, Base):
    """可追溯到文档、页码、章节和原始 block 的确定性文本片段。"""

    __tablename__ = "document_chunk"
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "knowledge_base_id"],
            ["document.id", "document.knowledge_base_id"],
            ondelete="CASCADE",
            name="fk_chunk_document_kb",
        ),
        UniqueConstraint("document_id", "chunk_index", name="uq_chunk_document_index"),
        CheckConstraint("chunk_index >= 0", name="ck_chunk_index"),
        CheckConstraint("token_count > 0", name="ck_chunk_token_count"),
        CheckConstraint("length(content) > 0", name="ck_chunk_content_nonempty"),
        Index("ix_chunk_kb_document_index", "knowledge_base_id", "document_id", "chunk_index"),
        # 与 0005 迁移保持一致，防止 Alembic autogenerate 把真实 HNSW 索引误判为漂移。
        Index(
            "ix_chunk_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 64},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False, default="dev-tenant")
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    # metadata 是 SQLAlchemy DeclarativeBase 的保留属性，因此 Python 侧使用 chunk_metadata。
    chunk_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON().with_variant(JSONB, "postgresql"), nullable=False, default=dict
    )
    # SQLite 单测使用 JSON variant；生产 PostgreSQL 严格使用 vector(512)。
    # 迁移前的 Phase 9.3 Chunk 会暂时为 NULL；新写入和 ready 文档始终有向量。
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(512).with_variant(JSON(), "sqlite"), nullable=True
    )

    document: Mapped["Document"] = relationship(back_populates="chunks")  # noqa: F821
