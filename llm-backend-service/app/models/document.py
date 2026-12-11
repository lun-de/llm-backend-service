"""知识库文档：记录安全文件引用、解析状态和可重试错误。"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utc_now


class Document(TimestampMixin, Base):
    """原始文件的持久化元数据；正文将在后续 Chunk 阶段进入数据库。"""

    __tablename__ = "document"
    __table_args__ = (
        UniqueConstraint("knowledge_base_id", "file_hash", name="uq_document_kb_hash"),
        UniqueConstraint("id", "knowledge_base_id", name="uq_document_id_kb"),
        CheckConstraint("file_type IN ('pdf', 'markdown', 'txt')", name="ck_document_file_type"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'parsed', 'chunked', 'ready', 'failed')",
            name="ck_document_status",
        ),
        CheckConstraint("file_size > 0", name="ck_document_file_size"),
        CheckConstraint("attempt_count >= 0", name="ck_document_attempt_count"),
        CheckConstraint("chunk_count >= 0", name="ck_document_chunk_count"),
        Index("ix_document_kb_status_created", "knowledge_base_id", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False, default="dev-tenant")
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("knowledge_base.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_type: Mapped[str] = mapped_column(String(32), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(255), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    classification: Mapped[str] = mapped_column(String(64), nullable=False, default="internal")
    trust_level: Mapped[str] = mapped_column(String(32), nullable=False, default="untrusted")
    security_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_scan")
    source: Mapped[str] = mapped_column(String(255), nullable=False, default="user_upload")
    security_metadata: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=dict
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(),
        onupdate=func.now(), nullable=False,
    )

    knowledge_base: Mapped["KnowledgeBase"] = relationship(back_populates="documents")  # noqa: F821
    chunks: Mapped[list["DocumentChunk"]] = relationship(  # noqa: F821
        back_populates="document", cascade="all, delete-orphan", passive_deletes=True
    )
