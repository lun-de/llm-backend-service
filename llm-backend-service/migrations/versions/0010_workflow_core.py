"""新增 Workflow 业务任务、执行、节点和事件表。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0010_workflow_core"
down_revision = "0009_memory_management"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = postgresql.JSONB(astext_type=sa.Text())
    op.create_table(
        "workflow_task",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("workflow_type", sa.String(64), nullable=False),
        sa.Column("workflow_version", sa.String(32), nullable=False),
        sa.Column("thread_id", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("input_payload", json_type, nullable=False),
        sa.Column("config_snapshot", json_type, nullable=False),
        sa.Column("result_payload", json_type, nullable=True),
        sa.Column("current_node", sa.String(128), nullable=True),
        sa.Column("error_code", sa.String(128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("error_type", sa.String(64), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("last_event_sequence", sa.Integer(), nullable=False),
        sa.Column("client_idempotency_key", sa.String(128), nullable=True),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("pause_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_owner", sa.String(128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("retry_count >= 0", name="ck_workflow_task_retry_count"),
        sa.CheckConstraint("row_version >= 1", name="ck_workflow_task_row_version"),
        sa.CheckConstraint("last_event_sequence >= 0", name="ck_workflow_task_event_sequence"),
        sa.CheckConstraint("status IN ('queued','running','paused','awaiting_approval','retry_scheduled','resuming','completed','failed','cancelling','cancelled','manual_review')", name="ck_workflow_task_status"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("thread_id"),
        sa.UniqueConstraint("user_id", "client_idempotency_key", name="uq_workflow_task_user_idempotency"),
    )
    op.create_index("ix_workflow_task_user_updated", "workflow_task", ["user_id", "updated_at", "id"])
    op.create_index("ix_workflow_task_dispatch", "workflow_task", ["status", "next_run_at", "lease_expires_at"])

    op.create_table(
        "workflow_execution",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("parent_execution_id", sa.Uuid(), nullable=True),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("trigger_type", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("worker_id", sa.String(128), nullable=True),
        sa.Column("start_checkpoint_id", sa.String(128), nullable=True),
        sa.Column("end_checkpoint_id", sa.String(128), nullable=True),
        sa.Column("current_node", sa.String(128), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("error_type", sa.String(64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("attempt_number >= 1", name="ck_workflow_execution_attempt"),
        sa.CheckConstraint("retry_count >= 0", name="ck_workflow_execution_retry"),
        sa.CheckConstraint("trigger_type IN ('start','resume','retry','recovery')", name="ck_workflow_execution_trigger"),
        sa.CheckConstraint("status IN ('pending','running','interrupted','completed','failed','cancelled')", name="ck_workflow_execution_status"),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflow_task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["parent_execution_id"], ["workflow_execution.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workflow_id", "attempt_number", name="uq_workflow_execution_attempt"),
    )
    op.create_index("ix_workflow_execution_task_created", "workflow_execution", ["workflow_id", "created_at"])

    op.create_table(
        "workflow_node_execution",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("execution_id", sa.Uuid(), nullable=False),
        sa.Column("node_name", sa.String(128), nullable=False),
        sa.Column("branch_key", sa.String(128), nullable=True),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("idempotency_key", sa.String(255), nullable=True),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("result_summary", sa.String(2000), nullable=True),
        sa.Column("error_code", sa.String(128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("error_type", sa.String(64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("attempt_number >= 1", name="ck_workflow_node_attempt"),
        sa.CheckConstraint("status IN ('running','completed','failed','skipped','unknown')", name="ck_workflow_node_status"),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflow_task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["execution_id"], ["workflow_execution.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index("ix_workflow_node_execution_lookup", "workflow_node_execution", ["workflow_id", "node_name", "created_at"])

    op.create_table(
        "workflow_event",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("execution_id", sa.Uuid(), nullable=True),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("node_name", sa.String(128), nullable=True),
        sa.Column("node_execution_id", sa.Uuid(), nullable=True),
        sa.Column("parent_execution_id", sa.Uuid(), nullable=True),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("summary", sa.String(1000), nullable=False),
        sa.Column("event_data", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("sequence >= 1", name="ck_workflow_event_sequence"),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflow_task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["execution_id"], ["workflow_execution.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["node_execution_id"], ["workflow_node_execution.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workflow_id", "sequence", name="uq_workflow_event_sequence"),
    )
    op.create_index("ix_workflow_event_task_sequence", "workflow_event", ["workflow_id", "sequence"])
    op.create_index("ix_workflow_event_execution_created", "workflow_event", ["execution_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_workflow_event_execution_created", table_name="workflow_event")
    op.drop_index("ix_workflow_event_task_sequence", table_name="workflow_event")
    op.drop_table("workflow_event")
    op.drop_index("ix_workflow_node_execution_lookup", table_name="workflow_node_execution")
    op.drop_table("workflow_node_execution")
    op.drop_index("ix_workflow_execution_task_created", table_name="workflow_execution")
    op.drop_table("workflow_execution")
    op.drop_index("ix_workflow_task_dispatch", table_name="workflow_task")
    op.drop_index("ix_workflow_task_user_updated", table_name="workflow_task")
    op.drop_table("workflow_task")
