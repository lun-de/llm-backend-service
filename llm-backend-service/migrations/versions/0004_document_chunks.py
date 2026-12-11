"""新增 Phase 9.3 非向量 Chunk 表和 chunked 文档状态。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0004_document_chunks"
down_revision = "0003_rag_constraints"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_knowledge_base_chunk_strategy",
        "knowledge_base",
        "chunk_strategy IN ('fixed_size', 'sliding_window', 'paragraph')",
    )
    op.drop_constraint("ck_document_status", "document", type_="check")
    op.create_check_constraint(
        "ck_document_status",
        "document",
        "status IN ('pending', 'processing', 'parsed', 'chunked', 'failed')",
    )
    op.create_table(
        "document_chunk",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("chunk_index >= 0", name="ck_chunk_index"),
        sa.CheckConstraint("token_count > 0", name="ck_chunk_token_count"),
        sa.CheckConstraint("length(content) > 0", name="ck_chunk_content_nonempty"),
        sa.ForeignKeyConstraint(
            ["document_id", "knowledge_base_id"],
            ["document.id", "document.knowledge_base_id"],
            name="fk_chunk_document_kb",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_id", "chunk_index", name="uq_chunk_document_index"),
    )
    op.create_index(
        "ix_chunk_kb_document_index",
        "document_chunk",
        ["knowledge_base_id", "document_id", "chunk_index"],
    )


def downgrade() -> None:
    op.drop_table("document_chunk")
    op.drop_constraint("ck_document_status", "document", type_="check")
    op.create_check_constraint(
        "ck_document_status",
        "document",
        "status IN ('pending', 'processing', 'parsed', 'failed')",
    )
    op.drop_constraint(
        "ck_knowledge_base_chunk_strategy", "knowledge_base", type_="check"
    )
