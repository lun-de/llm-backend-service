"""创建用户隔离的长期 Memory Core 主表。"""

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision = "0008_memory_core"
down_revision = "0007_agent_api"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Phase 9 已启用 vector；这里保持幂等，支持从裁剪后的数据库恢复迁移。
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "memory_record",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("memory_type", sa.String(32), nullable=False),
        sa.Column("memory_scope", sa.String(32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("structured_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("importance_score", sa.Numeric(4, 3), nullable=False),
        sa.Column("confidence_score", sa.Numeric(4, 3), nullable=False),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("source_reference", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column("normalized_content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("search_vector", postgresql.TSVECTOR(), nullable=True),
        sa.Column("embedding", Vector(512), nullable=True),
        sa.Column("embedding_provider", sa.String(64), nullable=False),
        sa.Column("embedding_model", sa.String(255), nullable=False),
        sa.Column("embedding_dimension", sa.Integer(), nullable=False, server_default="512"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_accessed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("access_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "memory_type IN ('episodic', 'semantic', 'preference', 'procedural')",
            name="ck_memory_type",
        ),
        sa.CheckConstraint("memory_scope IN ('session', 'user')", name="ck_memory_scope"),
        sa.CheckConstraint(
            "status IN ('active', 'superseded', 'expired', 'deleted')",
            name="ck_memory_status",
        ),
        sa.CheckConstraint(
            "source_type IN ('explicit', 'conversation', 'agent', 'manual')",
            name="ck_memory_source_type",
        ),
        sa.CheckConstraint(
            "importance_score >= 0 AND importance_score <= 1",
            name="ck_memory_importance_score",
        ),
        sa.CheckConstraint(
            "confidence_score >= 0 AND confidence_score <= 1",
            name="ck_memory_confidence_score",
        ),
        sa.CheckConstraint("access_count >= 0", name="ck_memory_access_count"),
        sa.CheckConstraint("version >= 1", name="ck_memory_version"),
        sa.CheckConstraint("embedding_dimension = 512", name="ck_memory_embedding_dimension"),
        sa.CheckConstraint("length(content) > 0", name="ck_memory_content_nonempty"),
        sa.CheckConstraint(
            "memory_scope <> 'session' OR conversation_id IS NOT NULL",
            name="ck_memory_session_conversation",
        ),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversation.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_memory_user_status_updated",
        "memory_record",
        ["user_id", "status", "updated_at", "id"],
    )
    op.create_index(
        "ix_memory_user_type_status",
        "memory_record",
        ["user_id", "memory_type", "status"],
    )
    op.create_index(
        "ix_memory_user_scope_status",
        "memory_record",
        ["user_id", "memory_scope", "status"],
    )
    op.create_index("ix_memory_expires_at", "memory_record", ["expires_at"])
    op.create_index(
        "uq_memory_user_type_hash_active",
        "memory_record",
        ["user_id", "memory_type", "content_hash"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index(
        "ix_memory_search_vector_gin",
        "memory_record",
        ["search_vector"],
        postgresql_using="gin",
    )
    op.create_index(
        "ix_memory_embedding_hnsw",
        "memory_record",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_with={"m": 16, "ef_construction": 64},
    )


def downgrade() -> None:
    op.drop_table("memory_record")
