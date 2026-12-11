"""知识库聚合根：冻结数据所有权以及后续 RAG 处理 Profile。"""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utc_now


class KnowledgeBase(TimestampMixin, Base):
    """一个用户隔离的知识空间；Embedding/Chunk 参数创建后不可变。"""

    __tablename__ = "knowledge_base"
    __table_args__ = (
        UniqueConstraint("tenant_id", "owner_id", "name", name="uq_knowledge_base_owner_name"),
        CheckConstraint("embedding_dimension = 512", name="ck_knowledge_base_embedding_dimension"),
        CheckConstraint("chunk_size > 0", name="ck_knowledge_base_chunk_size"),
        CheckConstraint(
            "chunk_strategy IN ('fixed_size', 'sliding_window', 'paragraph')",
            name="ck_knowledge_base_chunk_strategy",
        ),
        CheckConstraint(
            "chunk_overlap >= 0 AND chunk_overlap < chunk_size",
            name="ck_knowledge_base_chunk_overlap",
        ),
        Index("ix_knowledge_base_owner_updated", "tenant_id", "owner_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False, default="dev-tenant")
    owner_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(255), nullable=False)
    embedding_dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_strategy: Mapped[str] = mapped_column(String(64), nullable=False)
    chunk_size: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_overlap: Mapped[int] = mapped_column(Integer, nullable=False)
    department_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    classification: Mapped[str] = mapped_column(String(64), nullable=False, default="internal")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(),
        onupdate=func.now(), nullable=False,
    )

    documents: Mapped[list["Document"]] = relationship(  # noqa: F821
        back_populates="knowledge_base", cascade="all, delete-orphan", passive_deletes=True
    )


class KnowledgeBaseACL(TimestampMixin, Base):
    """知识库与权限组之间的资源级授权。默认拒绝，命中 allow 才可访问。"""

    __tablename__ = "knowledge_base_acl"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "knowledge_base_id", "group_id", "action",
            name="uq_knowledge_base_acl_group_action",
        ),
        CheckConstraint(
            "action IN ('read','write','manage')",
            name="ck_knowledge_base_acl_action",
        ),
        CheckConstraint("effect IN ('allow','deny')", name="ck_knowledge_base_acl_effect"),
        Index("ix_knowledge_base_acl_kb_action", "tenant_id", "knowledge_base_id", "action"),
        Index("ix_knowledge_base_acl_group", "tenant_id", "group_id", "action"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("security_tenant.id", ondelete="CASCADE"), nullable=False
    )
    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("knowledge_base.id", ondelete="CASCADE"), nullable=False
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("security_permission_group.id", ondelete="CASCADE"), nullable=False
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    effect: Mapped[str] = mapped_column(String(16), nullable=False, default="allow")
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
