"""固定 Phase 9.2 Profile、文件类型和文档状态约束。"""

from alembic import op

revision = "0003_rag_constraints"
down_revision = "0002_rag_documents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_knowledge_base_embedding_dimension", "knowledge_base", "embedding_dimension = 512"
    )
    op.create_check_constraint("ck_knowledge_base_chunk_size", "knowledge_base", "chunk_size > 0")
    op.create_check_constraint(
        "ck_knowledge_base_chunk_overlap",
        "knowledge_base",
        "chunk_overlap >= 0 AND chunk_overlap < chunk_size",
    )
    op.create_check_constraint(
        "ck_document_file_type", "document", "file_type IN ('pdf', 'markdown', 'txt')"
    )
    op.create_check_constraint(
        "ck_document_status",
        "document",
        "status IN ('pending', 'processing', 'parsed', 'failed')",
    )
    op.create_check_constraint("ck_document_file_size", "document", "file_size > 0")
    op.create_check_constraint("ck_document_attempt_count", "document", "attempt_count >= 0")
    op.create_check_constraint("ck_document_chunk_count", "document", "chunk_count >= 0")


def downgrade() -> None:
    op.drop_constraint("ck_document_chunk_count", "document", type_="check")
    op.drop_constraint("ck_document_attempt_count", "document", type_="check")
    op.drop_constraint("ck_document_file_size", "document", type_="check")
    op.drop_constraint("ck_document_status", "document", type_="check")
    op.drop_constraint("ck_document_file_type", "document", type_="check")
    op.drop_constraint("ck_knowledge_base_chunk_overlap", "knowledge_base", type_="check")
    op.drop_constraint("ck_knowledge_base_chunk_size", "knowledge_base", type_="check")
    op.drop_constraint("ck_knowledge_base_embedding_dimension", "knowledge_base", type_="check")
