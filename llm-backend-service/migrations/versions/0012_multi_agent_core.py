"""新增 Multi-Agent Collaboration、Task、Execution、Message 与 Conflict。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0012_multi_agent_core"
down_revision = "0011_workflow_approval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = postgresql.JSONB(astext_type=sa.Text())
    op.create_table(
        "multi_agent_collaboration",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("input_payload", json_type, nullable=False),
        sa.Column("policy_snapshot", json_type, nullable=False),
        sa.Column("agent_snapshots", json_type, nullable=False),
        sa.Column("result_payload", json_type, nullable=True),
        sa.Column("error_code", sa.String(128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("execution_count", sa.Integer(), nullable=False),
        sa.Column("llm_call_count", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False),
        sa.Column("estimated_cost", sa.Numeric(18, 8), nullable=False),
        sa.Column("current_round", sa.Integer(), nullable=False),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("last_message_sequence", sa.Integer(), nullable=False),
        sa.Column("client_idempotency_key", sa.String(128), nullable=True),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('queued','running','awaiting_approval','completed','failed','cancelling','cancelled')", name="ck_multi_agent_collaboration_status"),
        sa.CheckConstraint("row_version >= 1", name="ck_multi_agent_collaboration_version"),
        sa.CheckConstraint("execution_count >= 0", name="ck_multi_agent_execution_count"),
        sa.CheckConstraint("llm_call_count >= 0", name="ck_multi_agent_llm_calls"),
        sa.CheckConstraint("total_tokens >= 0", name="ck_multi_agent_total_tokens"),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflow_task.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workflow_id"),
        sa.UniqueConstraint("user_id", "client_idempotency_key", name="uq_multi_agent_user_idempotency"),
    )
    op.create_index("ix_multi_agent_collaboration_user_created", "multi_agent_collaboration", ["user_id", "created_at"])

    op.create_table(
        "multi_agent_task",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("collaboration_id", sa.Uuid(), nullable=False),
        sa.Column("parent_task_id", sa.Uuid(), nullable=True),
        sa.Column("task_key", sa.String(128), nullable=False),
        sa.Column("title", sa.String(256), nullable=False),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("capability", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("assigned_agent_id", sa.String(128), nullable=True),
        sa.Column("assigned_agent_version", sa.String(32), nullable=True),
        sa.Column("input_schema", sa.String(128), nullable=False),
        sa.Column("output_schema", sa.String(128), nullable=False),
        sa.Column("input_payload", json_type, nullable=False),
        sa.Column("output_payload", json_type, nullable=True),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("round_no", sa.Integer(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("timeout_seconds", sa.Float(), nullable=False),
        sa.Column("error_code", sa.String(128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('pending','assigned','running','completed','failed','cancelled','timeout')", name="ck_multi_agent_task_status"),
        sa.CheckConstraint("depth >= 0", name="ck_multi_agent_task_depth"),
        sa.CheckConstraint("round_no >= 0", name="ck_multi_agent_task_round"),
        sa.ForeignKeyConstraint(["collaboration_id"], ["multi_agent_collaboration.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["parent_task_id"], ["multi_agent_task.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("collaboration_id", "task_key", name="uq_multi_agent_task_key"),
        sa.UniqueConstraint("collaboration_id", "idempotency_key", name="uq_multi_agent_task_idempotency"),
    )
    op.create_index("ix_multi_agent_task_dispatch", "multi_agent_task", ["collaboration_id", "status", "priority"])

    op.create_table(
        "multi_agent_task_dependency",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("depends_on_task_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("task_id <> depends_on_task_id", name="ck_multi_agent_no_self_dependency"),
        sa.ForeignKeyConstraint(["task_id"], ["multi_agent_task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["depends_on_task_id"], ["multi_agent_task.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("task_id", "depends_on_task_id"),
    )
    op.create_table(
        "multi_agent_execution",
        sa.Column("id", sa.Uuid(), nullable=False), sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("agent_task_id", sa.Uuid(), nullable=True), sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("agent_id", sa.String(128), nullable=False), sa.Column("agent_version", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False), sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("model", sa.String(128), nullable=True), sa.Column("prompt_version", sa.String(64), nullable=True),
        sa.Column("llm_calls", sa.Integer(), nullable=False), sa.Column("tool_calls", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False), sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False), sa.Column("estimated_cost", sa.Numeric(18, 8), nullable=False),
        sa.Column("result_summary", sa.String(2000), nullable=True), sa.Column("error_code", sa.String(128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True), sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True), sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("attempt >= 1", name="ck_multi_agent_execution_attempt"),
        sa.CheckConstraint("status IN ('pending','running','completed','failed','cancelled','timeout')", name="ck_multi_agent_execution_status"),
        sa.ForeignKeyConstraint(["task_id"], ["multi_agent_task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["agent_task_id"], ["agent_task.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("task_id", "attempt", name="uq_multi_agent_execution_attempt"),
    )
    op.create_index("ix_multi_agent_execution_task_created", "multi_agent_execution", ["task_id", "created_at"])
    op.create_table(
        "multi_agent_message",
        sa.Column("id", sa.Uuid(), nullable=False), sa.Column("collaboration_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=True), sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("source_agent", sa.String(128), nullable=False), sa.Column("target_agent", sa.String(128), nullable=False),
        sa.Column("message_type", sa.String(64), nullable=False), sa.Column("payload_schema", sa.String(128), nullable=False),
        sa.Column("payload", json_type, nullable=False), sa.Column("correlation_id", sa.String(128), nullable=False),
        sa.Column("causation_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["collaboration_id"], ["multi_agent_collaboration.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["task_id"], ["multi_agent_task.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["causation_id"], ["multi_agent_message.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"), sa.UniqueConstraint("collaboration_id", "sequence", name="uq_multi_agent_message_sequence"),
    )
    op.create_index("ix_multi_agent_message_task_created", "multi_agent_message", ["task_id", "created_at"])
    op.create_table(
        "multi_agent_conflict",
        sa.Column("id", sa.Uuid(), nullable=False), sa.Column("collaboration_id", sa.Uuid(), nullable=False),
        sa.Column("conflict_type", sa.String(64), nullable=False), sa.Column("field_path", sa.String(512), nullable=False),
        sa.Column("candidate_payloads", json_type, nullable=False), sa.Column("status", sa.String(32), nullable=False),
        sa.Column("resolution_payload", json_type, nullable=True), sa.Column("resolution_rule", sa.String(128), nullable=True),
        sa.Column("reviewed_by", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["collaboration_id"], ["multi_agent_collaboration.id"], ondelete="CASCADE"),
        sa.CheckConstraint("status IN ('open','resolved','human_required')", name="ck_multi_agent_conflict_status"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_multi_agent_conflict_collaboration_status", "multi_agent_conflict", ["collaboration_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_multi_agent_conflict_collaboration_status", table_name="multi_agent_conflict")
    op.drop_table("multi_agent_conflict")
    op.drop_index("ix_multi_agent_message_task_created", table_name="multi_agent_message")
    op.drop_table("multi_agent_message")
    op.drop_index("ix_multi_agent_execution_task_created", table_name="multi_agent_execution")
    op.drop_table("multi_agent_execution")
    op.drop_table("multi_agent_task_dependency")
    op.drop_index("ix_multi_agent_task_dispatch", table_name="multi_agent_task")
    op.drop_table("multi_agent_task")
    op.drop_index("ix_multi_agent_collaboration_user_created", table_name="multi_agent_collaboration")
    op.drop_table("multi_agent_collaboration")
