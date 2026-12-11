"""Phase P2-P3：权限组授权展开与知识库资源 ACL。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0018_security_group_acl_auth"
down_revision = "0017_security_org_groups"
branch_labels = None
depends_on = None

_LOCAL_GROUP_ID = "c6cfccc9-eac4-44b4-bc09-461b79e7d0ba"
_LOCAL_ROLE_ID = "01fc0941-9499-4acc-9726-3d1361ddb756"  # tenant_admin：本地控制台完整管理权限


def upgrade() -> None:
    op.create_table(
        "knowledge_base_acl",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("effect", sa.String(16), nullable=False),
        sa.Column("created_by", sa.String(128), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["security_tenant.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["knowledge_base_id"], ["knowledge_base.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["group_id"], ["security_permission_group.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("tenant_id", "knowledge_base_id", "group_id", "action", name="uq_knowledge_base_acl_group_action"),
        sa.CheckConstraint("action IN ('read','write','manage')", name="ck_knowledge_base_acl_action"),
        sa.CheckConstraint("effect IN ('allow','deny')", name="ck_knowledge_base_acl_effect"),
    )
    op.create_index("ix_knowledge_base_acl_kb_action", "knowledge_base_acl", ["tenant_id", "knowledge_base_id", "action"])
    op.create_index("ix_knowledge_base_acl_group", "knowledge_base_acl", ["tenant_id", "group_id", "action"])

    # 本地开发身份进入正式 Membership，组权限通过同一条授权链生效。
    op.execute(
        sa.text(
            "INSERT INTO security_tenant_membership "
            "(tenant_id, user_id, department_ids, status) "
            "VALUES ('dev-tenant', 'dev-user', '[]'::jsonb, 'active') "
            "ON CONFLICT (tenant_id, user_id) DO UPDATE SET status='active'"
        )
    )
    op.execute(
        sa.text(
            "INSERT INTO security_group_role "
            "(id, tenant_id, group_id, role_id, scope_type, scope_id, conditions) "
            "VALUES (gen_random_uuid(), 'dev-tenant', CAST(:group_id AS uuid), CAST(:role_id AS uuid), 'tenant', NULL, '{}'::jsonb) "
            "ON CONFLICT (tenant_id, group_id, role_id, scope_type, scope_id) DO NOTHING"
        ).bindparams(group_id=_LOCAL_GROUP_ID, role_id=_LOCAL_ROLE_ID)
    )


def downgrade() -> None:
    op.drop_index("ix_knowledge_base_acl_group", table_name="knowledge_base_acl")
    op.drop_index("ix_knowledge_base_acl_kb_action", table_name="knowledge_base_acl")
    op.drop_table("knowledge_base_acl")
    op.execute(
        sa.text(
            "DELETE FROM security_group_role WHERE tenant_id='dev-tenant' "
            "AND group_id=CAST(:group_id AS uuid) AND role_id=CAST(:role_id AS uuid) "
            "AND scope_type='tenant'"
        ).bindparams(group_id=_LOCAL_GROUP_ID, role_id=_LOCAL_ROLE_ID)
    )
