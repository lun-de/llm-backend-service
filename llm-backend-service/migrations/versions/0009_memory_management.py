"""增加 Memory supersede、审计事件与用户设置。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0009_memory_management"
down_revision = "0008_memory_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "memory_record", sa.Column("supersedes_id", sa.Uuid(), nullable=True)
    )
    op.add_column(
        "memory_record",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_memory_supersedes",
        "memory_record",
        "memory_record",
        ["supersedes_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "memory_audit_event",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("memory_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("actor_type", sa.String(32), nullable=False),
        sa.Column("old_version", sa.Integer(), nullable=True),
        sa.Column("new_version", sa.Integer(), nullable=True),
        sa.Column("reason_code", sa.String(128), nullable=False),
        sa.Column(
            "event_data",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint(
            "event_type IN ('insert', 'update', 'merge', 'supersede', "
            "'expire', 'delete', 'retrieve', 'reject')",
            name="ck_memory_audit_event_type",
        ),
        sa.CheckConstraint(
            "actor_type IN ('user', 'system', 'agent')",
            name="ck_memory_audit_actor_type",
        ),
        sa.ForeignKeyConstraint(
            ["memory_id"], ["memory_record.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_memory_audit_user_created",
        "memory_audit_event",
        ["user_id", "created_at", "id"],
    )
    op.create_index(
        "ix_memory_audit_memory_created",
        "memory_audit_event",
        ["memory_id", "created_at"],
    )

    op.create_table(
        "memory_user_setting",
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("memory_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "auto_extract_enabled", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "allowed_types",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "short_term_ttl_seconds", sa.Integer(), nullable=False, server_default="1800"
        ),
        sa.Column("retrieval_top_k", sa.Integer(), nullable=False, server_default="5"),
        sa.Column(
            "context_token_budget", sa.Integer(), nullable=False, server_default="2000"
        ),
        sa.Column(
            "sensitive_policy", sa.String(32), nullable=False, server_default="strict"
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("short_term_ttl_seconds >= 60", name="ck_memory_setting_ttl"),
        sa.CheckConstraint("retrieval_top_k >= 1", name="ck_memory_setting_top_k"),
        sa.CheckConstraint(
            "context_token_budget >= 128", name="ck_memory_setting_token_budget"
        ),
        sa.CheckConstraint("version >= 1", name="ck_memory_setting_version"),
        sa.CheckConstraint(
            "sensitive_policy IN ('strict')", name="ck_memory_setting_sensitive"
        ),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade() -> None:
    op.drop_table("memory_user_setting")
    op.drop_table("memory_audit_event")
    op.drop_constraint("fk_memory_supersedes", "memory_record", type_="foreignkey")
    op.drop_column("memory_record", "deleted_at")
    op.drop_column("memory_record", "supersedes_id")
