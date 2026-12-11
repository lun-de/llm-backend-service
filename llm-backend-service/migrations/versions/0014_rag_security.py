"""为 RAG 资源增加可信租户过滤和内容安全元数据。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0014_rag_security"
down_revision = "0013_security_governance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = postgresql.JSONB(astext_type=sa.Text())
    op.add_column("knowledge_base", sa.Column("tenant_id", sa.String(128), nullable=True))
    op.add_column("knowledge_base", sa.Column("department_id", sa.String(128), nullable=True))
    op.add_column("knowledge_base", sa.Column("classification", sa.String(64), nullable=True))
    op.execute("UPDATE knowledge_base SET tenant_id='dev-tenant', classification='internal'")
    op.alter_column("knowledge_base", "tenant_id", nullable=False)
    op.alter_column("knowledge_base", "classification", nullable=False)
    op.drop_constraint("uq_knowledge_base_owner_name", "knowledge_base", type_="unique")
    op.create_unique_constraint(
        "uq_knowledge_base_owner_name", "knowledge_base", ["tenant_id", "owner_id", "name"]
    )
    op.drop_index("ix_knowledge_base_owner_updated", table_name="knowledge_base")
    op.create_index(
        "ix_knowledge_base_owner_updated", "knowledge_base",
        ["tenant_id", "owner_id", "updated_at"],
    )

    op.add_column("document", sa.Column("tenant_id", sa.String(128), nullable=True))
    op.add_column("document", sa.Column("classification", sa.String(64), nullable=True))
    op.add_column("document", sa.Column("trust_level", sa.String(32), nullable=True))
    op.add_column("document", sa.Column("security_status", sa.String(32), nullable=True))
    op.add_column("document", sa.Column("source", sa.String(255), nullable=True))
    op.add_column("document", sa.Column("security_metadata", json_type, nullable=True))
    op.execute(
        "UPDATE document SET tenant_id='dev-tenant', classification='internal', "
        "trust_level='untrusted', security_status='safe', source='legacy_upload', "
        "security_metadata='{}'::jsonb"
    )
    for column in ("tenant_id", "classification", "trust_level", "security_status", "source", "security_metadata"):
        op.alter_column("document", column, nullable=False)

    op.add_column("document_chunk", sa.Column("tenant_id", sa.String(128), nullable=True))
    op.execute("UPDATE document_chunk SET tenant_id='dev-tenant'")
    op.alter_column("document_chunk", "tenant_id", nullable=False)
    op.create_index(
        "ix_chunk_tenant_kb_document", "document_chunk",
        ["tenant_id", "knowledge_base_id", "document_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_chunk_tenant_kb_document", table_name="document_chunk")
    op.drop_column("document_chunk", "tenant_id")
    for column in ("security_metadata", "source", "security_status", "trust_level", "classification", "tenant_id"):
        op.drop_column("document", column)
    op.drop_index("ix_knowledge_base_owner_updated", table_name="knowledge_base")
    op.create_index("ix_knowledge_base_owner_updated", "knowledge_base", ["owner_id", "updated_at"])
    op.drop_constraint("uq_knowledge_base_owner_name", "knowledge_base", type_="unique")
    op.create_unique_constraint("uq_knowledge_base_owner_name", "knowledge_base", ["owner_id", "name"])
    op.drop_column("knowledge_base", "classification")
    op.drop_column("knowledge_base", "department_id")
    op.drop_column("knowledge_base", "tenant_id")
