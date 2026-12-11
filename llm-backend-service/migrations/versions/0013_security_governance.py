"""新增 Phase 14 Security Governance 权威数据表。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0013_security_governance"
down_revision = "0012_multi_agent_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = postgresql.JSONB(astext_type=sa.Text())
    op.create_table(
        "security_tenant",
        sa.Column("id", sa.String(128), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("policy_version >= 1", name="ck_security_tenant_policy_version"),
        sa.CheckConstraint("status IN ('active','suspended')", name="ck_security_tenant_status"),
    )
    op.create_table(
        "security_tenant_membership",
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("department_ids", json_type, nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["security_tenant.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("tenant_id", "user_id"),
        sa.CheckConstraint("status IN ('active','suspended')", name="ck_security_membership_status"),
    )
    op.create_index("ix_security_membership_user", "security_tenant_membership", ["user_id", "status"])
    op.create_table(
        "security_role",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=True),
        sa.Column("code", sa.String(128), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["security_tenant.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_security_role_tenant_code"),
    )
    op.create_index("ix_security_role_tenant", "security_role", ["tenant_id", "enabled"])
    op.create_table(
        "security_permission",
        sa.Column("code", sa.String(160), primary_key=True),
        sa.Column("description", sa.String(1000), nullable=False),
        sa.Column("resource_type", sa.String(64), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("risk_level", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "security_role_permission",
        sa.Column("role_id", sa.Uuid(), nullable=False),
        sa.Column("permission_code", sa.String(160), nullable=False),
        sa.ForeignKeyConstraint(["role_id"], ["security_role.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["permission_code"], ["security_permission.code"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("role_id", "permission_code"),
    )
    op.create_table(
        "security_user_role",
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("role_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["security_tenant.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["role_id"], ["security_role.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("tenant_id", "user_id", "role_id"),
    )
    op.create_index("ix_security_user_role_subject", "security_user_role", ["tenant_id", "user_id"])
    op.create_table(
        "security_resource_grant",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("subject_type", sa.String(32), nullable=False),
        sa.Column("subject_id", sa.String(128), nullable=False),
        sa.Column("resource_type", sa.String(64), nullable=False),
        sa.Column("resource_id", sa.String(128), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("effect", sa.String(16), nullable=False),
        sa.Column("conditions", json_type, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["security_tenant.id"], ondelete="CASCADE"),
        sa.CheckConstraint("effect IN ('allow','deny')", name="ck_security_grant_effect"),
    )
    op.create_index("ix_security_grant_resource", "security_resource_grant", ["tenant_id", "resource_type", "resource_id"])
    op.create_index("ix_security_grant_subject", "security_resource_grant", ["tenant_id", "subject_type", "subject_id"])
    op.create_table(
        "security_policy",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("code", sa.String(128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("effect", sa.String(32), nullable=False),
        sa.Column("actions", json_type, nullable=False),
        sa.Column("resource_types", json_type, nullable=False),
        sa.Column("conditions", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["security_tenant.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("tenant_id", "code", "version", name="uq_security_policy_version"),
    )
    op.create_index("ix_security_policy_active", "security_policy", ["tenant_id", "enabled", "priority"])
    op.create_table(
        "security_policy_history",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("policy_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("changed_by", sa.String(128), nullable=False),
        sa.Column("snapshot", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["policy_id"], ["security_policy.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_security_policy_history", "security_policy_history", ["policy_id", "version"])
    op.create_table(
        "security_audit_log",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("trace_id", sa.String(128), nullable=True),
        sa.Column("session_id", sa.String(128), nullable=True),
        sa.Column("agent_id", sa.String(128), nullable=True),
        sa.Column("workflow_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("tool_name", sa.String(128), nullable=True),
        sa.Column("action", sa.String(128), nullable=False),
        sa.Column("resource_type", sa.String(64), nullable=False),
        sa.Column("resource_id", sa.String(128), nullable=True),
        sa.Column("policy_id", sa.String(128), nullable=True),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("risk_level", sa.String(16), nullable=False),
        sa.Column("reason_code", sa.String(128), nullable=False),
        sa.Column("event_data", json_type, nullable=False),
        sa.Column("previous_hash", sa.String(64), nullable=True),
        sa.Column("event_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_security_audit_tenant_created", "security_audit_log", ["tenant_id", "created_at", "id"])
    op.create_index("ix_security_audit_user_created", "security_audit_log", ["user_id", "created_at", "id"])
    op.create_index("ix_security_audit_trace", "security_audit_log", ["trace_id"])
    op.create_table(
        "security_event",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=True),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("summary", sa.String(1000), nullable=False),
        sa.Column("details", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_security_event_tenant_status", "security_event", ["tenant_id", "status", "created_at"])
    op.create_index("ix_security_event_request", "security_event", ["request_id"])

    # 兼容现有单用户本地数据；生产环境必须显式创建真实 Tenant 和 Membership。
    op.execute(
        sa.text(
            "INSERT INTO security_tenant (id, name, status, policy_version) "
            "VALUES ('dev-tenant', 'Development Tenant', 'active', 1)"
        )
    )


def downgrade() -> None:
    for table in (
        "security_event", "security_audit_log", "security_policy_history",
        "security_policy", "security_resource_grant", "security_user_role",
        "security_role_permission", "security_permission", "security_role",
        "security_tenant_membership", "security_tenant",
    ):
        op.drop_table(table)
