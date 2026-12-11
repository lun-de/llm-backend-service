"""新增 Workflow 人工审批与审计表。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0011_workflow_approval"
down_revision = "0010_workflow_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = postgresql.JSONB(astext_type=sa.Text())
    op.create_table(
        "workflow_approval",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("execution_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("action_type", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("request_payload", json_type, nullable=False),
        sa.Column("decision_payload", json_type, nullable=True),
        sa.Column("decision_comment", sa.String(2000), nullable=True),
        sa.Column("decided_by", sa.String(128), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('pending','approved','rejected','cancelled')", name="ck_workflow_approval_status"),
        sa.CheckConstraint("row_version >= 1", name="ck_workflow_approval_version"),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflow_task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["execution_id"], ["workflow_execution.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_workflow_approval_task_status",
        "workflow_approval",
        ["workflow_id", "status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_approval_task_status", table_name="workflow_approval")
    op.drop_table("workflow_approval")
