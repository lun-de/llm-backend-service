"""启用 pgvector 并为每个 Chunk 增加固定 512 维向量。"""

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

revision = "0005_pgvector_embeddings"
down_revision = "0004_document_chunks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # Phase 9.3 的旧 Chunk 必须无损保留。它们暂时没有向量，文档重新处理成功后，
    # 应用会在一个事务中用完整的 Chunk+Embedding 新版本替换它们并进入 ready。
    op.add_column("document_chunk", sa.Column("embedding", Vector(512), nullable=True))
    op.drop_constraint("ck_document_status", "document", type_="check")
    op.create_check_constraint(
        "ck_document_status",
        "document",
        "status IN ('pending', 'processing', 'parsed', 'chunked', 'ready', 'failed')",
    )
    op.create_index(
        "ix_chunk_embedding_hnsw",
        "document_chunk",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
        postgresql_with={"m": 16, "ef_construction": 64},
    )


def downgrade() -> None:
    op.drop_index("ix_chunk_embedding_hnsw", table_name="document_chunk")
    op.drop_column("document_chunk", "embedding")
    op.drop_constraint("ck_document_status", "document", type_="check")
    op.create_check_constraint(
        "ck_document_status",
        "document",
        "status IN ('pending', 'processing', 'parsed', 'chunked', 'failed')",
    )
    op.execute("DROP EXTENSION IF EXISTS vector")
