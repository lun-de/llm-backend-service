"""为 Workflow、Checkpoint 和审批增加 Tenant 与安全绑定字段。"""

from alembic import op
import sqlalchemy as sa

revision = "0015_workflow_security"
down_revision = "0014_rag_security"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workflow_task", sa.Column("tenant_id", sa.String(128), nullable=True))
    op.execute("UPDATE workflow_task SET tenant_id='dev-tenant'")
    op.alter_column("workflow_task", "tenant_id", nullable=False)
    op.drop_constraint("uq_workflow_task_user_idempotency", "workflow_task", type_="unique")
    op.create_unique_constraint(
        "uq_workflow_task_user_idempotency", "workflow_task",
        ["tenant_id", "user_id", "client_idempotency_key"],
    )
    op.drop_index("ix_workflow_task_user_updated", table_name="workflow_task")
    op.create_index(
        "ix_workflow_task_user_updated", "workflow_task",
        ["tenant_id", "user_id", "updated_at", "id"],
    )

    op.add_column("workflow_approval", sa.Column("tenant_id", sa.String(128), nullable=True))
    op.add_column("workflow_approval", sa.Column("requester_id", sa.String(128), nullable=True))
    op.add_column("workflow_approval", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("workflow_approval", sa.Column("operation_digest", sa.String(64), nullable=True))
    op.add_column("workflow_approval", sa.Column("required_permission", sa.String(160), nullable=True))
    op.add_column("workflow_approval", sa.Column("risk_level", sa.String(16), nullable=True))
    op.add_column("workflow_approval", sa.Column("allow_self_approval", sa.Boolean(), nullable=True))
    op.execute(
        "UPDATE workflow_approval SET tenant_id='dev-tenant', requester_id=user_id, "
        "operation_digest=repeat('0',64), risk_level='medium', allow_self_approval=true"
    )
    for column in ("tenant_id", "requester_id", "operation_digest", "risk_level", "allow_self_approval"):
        op.alter_column("workflow_approval", column, nullable=False)


def downgrade() -> None:
    for column in (
        "allow_self_approval", "risk_level", "required_permission", "operation_digest",
        "expires_at", "requester_id", "tenant_id",
    ):
        op.drop_column("workflow_approval", column)
    op.drop_index("ix_workflow_task_user_updated", table_name="workflow_task")
    op.create_index("ix_workflow_task_user_updated", "workflow_task", ["user_id", "updated_at", "id"])
    op.drop_constraint("uq_workflow_task_user_idempotency", "workflow_task", type_="unique")
    op.create_unique_constraint(
        "uq_workflow_task_user_idempotency", "workflow_task",
        ["user_id", "client_idempotency_key"],
    )
    op.drop_column("workflow_task", "tenant_id")
