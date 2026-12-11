"""与 Conversation/Agent State 分表存储的长期 Agent Memory。"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, utc_now

_JSON = JSON().with_variant(JSONB, "postgresql")


class Memory(TimestampMixin, Base):
    """用户隔离的长期记忆主表。

    Embedding 和 search_vector 在 Phase 11.2 只建立数据承载能力；真正的生成、
    混合检索和排名分别由后续 Storage/Retrieval 阶段实现。
    """

    __tablename__ = "memory_record"
    __table_args__ = (
        CheckConstraint(
            "memory_type IN ('episodic', 'semantic', 'preference', 'procedural')",
            name="ck_memory_type",
        ),
        CheckConstraint(
            "memory_scope IN ('session', 'user')", name="ck_memory_scope"
        ),
        CheckConstraint(
            "status IN ('active', 'superseded', 'expired', 'deleted')",
            name="ck_memory_status",
        ),
        CheckConstraint(
            "source_type IN ('explicit', 'conversation', 'agent', 'manual')",
            name="ck_memory_source_type",
        ),
        CheckConstraint(
            "importance_score >= 0 AND importance_score <= 1",
            name="ck_memory_importance_score",
        ),
        CheckConstraint(
            "confidence_score >= 0 AND confidence_score <= 1",
            name="ck_memory_confidence_score",
        ),
        CheckConstraint("access_count >= 0", name="ck_memory_access_count"),
        CheckConstraint("version >= 1", name="ck_memory_version"),
        CheckConstraint(
            "embedding_dimension = 512", name="ck_memory_embedding_dimension"
        ),
        CheckConstraint("length(content) > 0", name="ck_memory_content_nonempty"),
        CheckConstraint(
            "memory_scope <> 'session' OR conversation_id IS NOT NULL",
            name="ck_memory_session_conversation",
        ),
        Index("ix_memory_user_status_updated", "tenant_id", "user_id", "status", "updated_at", "id"),
        Index("ix_memory_user_type_status", "user_id", "memory_type", "status"),
        Index("ix_memory_user_scope_status", "user_id", "memory_scope", "status"),
        Index("ix_memory_expires_at", "expires_at"),
        Index(
            "ix_memory_search_vector_gin",
            "search_vector",
            postgresql_using="gin",
        ),
        Index(
            "ix_memory_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 64},
        ),
        Index(
            "uq_memory_user_type_hash_active",
            "tenant_id", "user_id",
            "memory_type",
            "content_hash",
            unique=True,
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False, default="dev-tenant")
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("conversation.id", ondelete="SET NULL"), nullable=True
    )
    memory_type: Mapped[str] = mapped_column(String(32), nullable=False)
    memory_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    structured_data: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False, default=dict)
    importance_score: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    confidence_score: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_reference: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    normalized_content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # SQLite 测试使用 Text/JSON variant；生产 PostgreSQL 使用 tsvector/vector(512)。
    search_vector: Mapped[str | None] = mapped_column(
        TSVECTOR().with_variant(Text(), "sqlite"), nullable=True
    )
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(512).with_variant(JSON(), "sqlite"), nullable=True
    )
    embedding_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(255), nullable=False)
    embedding_dimension: Mapped[int] = mapped_column(Integer, nullable=False, default=512)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_accessed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    access_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("memory_record.id", ondelete="SET NULL"), nullable=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class MemoryAuditEvent(TimestampMixin, Base):
    """不复制 Memory 正文的追加式审计事件。"""

    __tablename__ = "memory_audit_event"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('insert', 'update', 'merge', 'supersede', "
            "'expire', 'delete', 'retrieve', 'reject')",
            name="ck_memory_audit_event_type",
        ),
        CheckConstraint(
            "actor_type IN ('user', 'system', 'agent')",
            name="ck_memory_audit_actor_type",
        ),
        Index(
            "ix_memory_audit_user_created",
            "tenant_id",
            "user_id",
            "created_at",
            "id",
        ),
        Index("ix_memory_audit_memory_created", "memory_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False, default="dev-tenant")
    memory_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("memory_record.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    old_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    new_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reason_code: Mapped[str] = mapped_column(String(128), nullable=False)
    event_data: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False, default=dict)


class MemoryUserSetting(TimestampMixin, Base):
    """用户可控制的 Memory 开关和受部署上限约束的偏好。"""

    __tablename__ = "memory_user_setting"
    __table_args__ = (
        CheckConstraint("short_term_ttl_seconds >= 60", name="ck_memory_setting_ttl"),
        CheckConstraint("retrieval_top_k >= 1", name="ck_memory_setting_top_k"),
        CheckConstraint(
            "context_token_budget >= 128", name="ck_memory_setting_token_budget"
        ),
        CheckConstraint("version >= 1", name="ck_memory_setting_version"),
        CheckConstraint(
            "sensitive_policy IN ('strict')", name="ck_memory_setting_sensitive"
        ),
    )

    tenant_id: Mapped[str] = mapped_column(
        String(128), primary_key=True, default="dev-tenant"
    )
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    memory_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    auto_extract_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    allowed_types: Mapped[list[str]] = mapped_column(_JSON, nullable=False, default=list)
    short_term_ttl_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1_800
    )
    retrieval_top_k: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    context_token_budget: Mapped[int] = mapped_column(
        Integer, nullable=False, default=2_000
    )
    sensitive_policy: Mapped[str] = mapped_column(
        String(32), nullable=False, default="strict"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
