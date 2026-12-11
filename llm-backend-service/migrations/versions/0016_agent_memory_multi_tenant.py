"""为 Agent、Multi-Agent 与 Memory 增加完整 Tenant 隔离。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0016_agent_memory_multi_tenant"
down_revision = "0015_workflow_security"
branch_labels = None
depends_on = None


def _backfill_required_tenant(table: str) -> None:
    """历史数据归入显式开发租户，再收紧为非空字段。"""

    op.execute(f"UPDATE {table} SET tenant_id='dev-tenant' WHERE tenant_id IS NULL")
    op.alter_column(table, "tenant_id", nullable=False)


def upgrade() -> None:
    json_type = postgresql.JSONB(astext_type=sa.Text())

    op.add_column(
        "agent_task", sa.Column("tenant_id", sa.String(128), nullable=True)
    )
    _backfill_required_tenant("agent_task")
    op.drop_index("ix_agent_task_user_updated", table_name="agent_task")
    op.create_index(
        "ix_agent_task_user_updated",
        "agent_task",
        ["tenant_id", "user_id", "updated_at", "id"],
    )

    op.add_column(
        "multi_agent_collaboration",
        sa.Column("tenant_id", sa.String(128), nullable=True),
    )
    op.add_column(
        "multi_agent_collaboration",
        sa.Column(
            "security_snapshot",
            json_type,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    _backfill_required_tenant("multi_agent_collaboration")
    op.drop_constraint(
        "uq_multi_agent_user_idempotency",
        "multi_agent_collaboration",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_multi_agent_user_idempotency",
        "multi_agent_collaboration",
        ["tenant_id", "user_id", "client_idempotency_key"],
    )
    op.drop_index(
        "ix_multi_agent_collaboration_user_created",
        table_name="multi_agent_collaboration",
    )
    op.create_index(
        "ix_multi_agent_collaboration_user_created",
        "multi_agent_collaboration",
        ["tenant_id", "user_id", "created_at"],
    )

    op.add_column(
        "memory_record", sa.Column("tenant_id", sa.String(128), nullable=True)
    )
    _backfill_required_tenant("memory_record")
    op.drop_index("ix_memory_user_status_updated", table_name="memory_record")
    op.create_index(
        "ix_memory_user_status_updated",
        "memory_record",
        ["tenant_id", "user_id", "status", "updated_at", "id"],
    )
    op.drop_index("uq_memory_user_type_hash_active", table_name="memory_record")
    op.create_index(
        "uq_memory_user_type_hash_active",
        "memory_record",
        ["tenant_id", "user_id", "memory_type", "content_hash"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )

    op.add_column(
        "memory_audit_event",
        sa.Column("tenant_id", sa.String(128), nullable=True),
    )
    _backfill_required_tenant("memory_audit_event")
    op.drop_index("ix_memory_audit_user_created", table_name="memory_audit_event")
    op.create_index(
        "ix_memory_audit_user_created",
        "memory_audit_event",
        ["tenant_id", "user_id", "created_at", "id"],
    )

    # 用户设置从全局 user_id 主键升级为 (tenant_id, user_id) 复合主键。
    op.add_column(
        "memory_user_setting",
        sa.Column("tenant_id", sa.String(128), nullable=True),
    )
    _backfill_required_tenant("memory_user_setting")
    op.drop_constraint(
        "memory_user_setting_pkey", "memory_user_setting", type_="primary"
    )
    op.create_primary_key(
        "memory_user_setting_pkey",
        "memory_user_setting",
        ["tenant_id", "user_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "memory_user_setting_pkey", "memory_user_setting", type_="primary"
    )
    op.create_primary_key(
        "memory_user_setting_pkey", "memory_user_setting", ["user_id"]
    )
    op.drop_column("memory_user_setting", "tenant_id")

    op.drop_index("ix_memory_audit_user_created", table_name="memory_audit_event")
    op.create_index(
        "ix_memory_audit_user_created",
        "memory_audit_event",
        ["user_id", "created_at", "id"],
    )
    op.drop_column("memory_audit_event", "tenant_id")

    op.drop_index("uq_memory_user_type_hash_active", table_name="memory_record")
    op.create_index(
        "uq_memory_user_type_hash_active",
        "memory_record",
        ["user_id", "memory_type", "content_hash"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.drop_index("ix_memory_user_status_updated", table_name="memory_record")
    op.create_index(
        "ix_memory_user_status_updated",
        "memory_record",
        ["user_id", "status", "updated_at", "id"],
    )
    op.drop_column("memory_record", "tenant_id")

    op.drop_index(
        "ix_multi_agent_collaboration_user_created",
        table_name="multi_agent_collaboration",
    )
    op.create_index(
        "ix_multi_agent_collaboration_user_created",
        "multi_agent_collaboration",
        ["user_id", "created_at"],
    )
    op.drop_constraint(
        "uq_multi_agent_user_idempotency",
        "multi_agent_collaboration",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_multi_agent_user_idempotency",
        "multi_agent_collaboration",
        ["user_id", "client_idempotency_key"],
    )
    op.drop_column("multi_agent_collaboration", "security_snapshot")
    op.drop_column("multi_agent_collaboration", "tenant_id")

    op.drop_index("ix_agent_task_user_updated", table_name="agent_task")
    op.create_index(
        "ix_agent_task_user_updated",
        "agent_task",
        ["user_id", "updated_at", "id"],
    )
    op.drop_column("agent_task", "tenant_id")
