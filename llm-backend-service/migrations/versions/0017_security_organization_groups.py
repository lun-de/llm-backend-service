"""Phase P1：组织架构、权限组与角色作用域基础模型。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0017_security_org_groups"
down_revision = "0016_agent_memory_multi_tenant"
branch_labels = None
depends_on = None


_ROLE_IDS = {
    "platform_admin": "b875230d-86e0-4a42-aeed-8ef5284343b4",
    "tenant_admin": "01fc0941-9499-4acc-9726-3d1361ddb756",
    "knowledge_base_admin": "a77d7d2b-643b-4f94-b097-6ccf8c60a2cb",
    "knowledge_base_editor": "2f5f4272-3b8f-474f-8975-623bb672aee6",
    "knowledge_base_reader": "97a0bb90-054e-4a04-a1cc-1609921cf3c7",
    "knowledge_base_query_only": "5c97314e-5491-4602-8b88-c97ffb70b036",
    "security_auditor": "45cbe112-20e9-41f7-a18e-9355ab026c92",
    "oncall_operator": "6ae8add1-1de3-4882-9bdf-8d8a0d194974",
}

_DEV_ORG_ID = "2fb8ea2c-af86-4606-83ce-32cc827189c5"
_LOCAL_GROUP_ID = "c6cfccc9-eac4-44b4-bc09-461b79e7d0ba"


def _permission_rows() -> list[dict[str, str]]:
    rows = [
        ("knowledge_base:read", "查看知识库", "knowledge_base", "read", "low"),
        ("knowledge_base:create", "创建知识库", "knowledge_base", "create", "medium"),
        ("knowledge_base:update", "修改知识库", "knowledge_base", "update", "medium"),
        ("knowledge_base:delete", "删除知识库", "knowledge_base", "delete", "high"),
        ("knowledge_base:manage_acl", "管理知识库授权", "knowledge_base", "manage_acl", "high"),
        ("knowledge_document:read", "查看知识库文档", "knowledge_document", "read", "low"),
        ("knowledge_document:upload", "上传知识库文档", "knowledge_document", "upload", "medium"),
        ("knowledge_document:delete", "删除知识库文档", "knowledge_document", "delete", "high"),
        ("knowledge_document:reprocess", "重新处理知识库文档", "knowledge_document", "reprocess", "medium"),
        ("knowledge_retrieval:query", "执行知识库检索", "knowledge_retrieval", "query", "low"),
        ("knowledge_retrieval:answer", "基于知识库生成回答", "knowledge_retrieval", "answer", "medium"),
        ("security.org.read", "查看组织架构", "security_org", "read", "low"),
        ("security.org.write", "维护组织架构", "security_org", "write", "high"),
        ("security.group.read", "查看权限组", "security_group", "read", "low"),
        ("security.group.write", "维护权限组", "security_group", "write", "high"),
        ("security.role.read", "查看角色和权限", "security_role", "read", "low"),
        ("security.role.write", "维护角色和权限", "security_role", "write", "critical"),
        ("security.policy.read", "查看安全策略", "security_policy", "read", "medium"),
        ("security.policy.write", "维护安全策略", "security_policy", "write", "critical"),
        ("security.approval.read", "查看安全审批记录", "security_approval", "read", "medium"),
        ("security.audit.read", "查看安全审计", "security_audit", "read", "medium"),
        ("security.event.read", "查看安全事件", "security_event", "read", "medium"),
        ("error:read", "查询错误日志", "error", "read", "medium"),
        ("error:collect", "归集错误日志", "error", "collect", "high"),
        ("event:read", "查看业务事件", "event", "read", "low"),
        ("event:update", "更新业务事件", "event", "update", "medium"),
        ("event:close", "关闭业务事件", "event", "close", "high"),
    ]
    return [
        {
            "code": code,
            "description": description,
            "resource_type": resource_type,
            "action": action,
            "risk_level": risk_level,
        }
        for code, description, resource_type, action, risk_level in rows
    ]


def _role_permissions() -> dict[str, list[str]]:
    kb_all = [
        "knowledge_base:read", "knowledge_base:create", "knowledge_base:update",
        "knowledge_base:delete", "knowledge_base:manage_acl", "knowledge_document:read",
        "knowledge_document:upload", "knowledge_document:delete", "knowledge_document:reprocess",
        "knowledge_retrieval:query", "knowledge_retrieval:answer",
    ]
    return {
        "platform_admin": [row["code"] for row in _permission_rows()],
        "tenant_admin": [
            "security.org.read", "security.org.write", "security.group.read", "security.group.write",
            "security.role.read", "security.role.write", "security.policy.read", "security.policy.write",
            "security.approval.read", *kb_all,
        ],
        "knowledge_base_admin": kb_all,
        "knowledge_base_editor": [
            "knowledge_base:read", "knowledge_document:read", "knowledge_document:upload",
            "knowledge_document:delete", "knowledge_document:reprocess",
            "knowledge_retrieval:query", "knowledge_retrieval:answer",
        ],
        "knowledge_base_reader": [
            "knowledge_base:read", "knowledge_document:read", "knowledge_retrieval:query",
            "knowledge_retrieval:answer",
        ],
        "knowledge_base_query_only": ["knowledge_retrieval:query", "knowledge_retrieval:answer"],
        "security_auditor": [
            "security.org.read", "security.group.read", "security.role.read",
            "security.policy.read", "security.approval.read", "security.audit.read", "security.event.read",
        ],
        "oncall_operator": ["error:read", "error:collect", "event:read", "event:update", "event:close"],
    }


def upgrade() -> None:
    json_type = postgresql.JSONB(astext_type=sa.Text())

    op.create_table(
        "security_organization_unit",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("code", sa.String(128), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("unit_type", sa.String(32), nullable=False),
        sa.Column("path", sa.String(2000), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["security_tenant.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["parent_id"], ["security_organization_unit.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_security_org_unit_tenant_code"),
        sa.CheckConstraint("unit_type IN ('company','division','department','team')", name="ck_security_org_unit_type"),
        sa.CheckConstraint("status IN ('active','suspended')", name="ck_security_org_unit_status"),
        sa.CheckConstraint("level >= 0", name="ck_security_org_unit_level"),
    )
    op.create_index("ix_security_org_unit_parent", "security_organization_unit", ["tenant_id", "parent_id", "status"])

    op.create_table(
        "security_user_organization",
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("organization_unit_id", sa.Uuid(), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["security_tenant.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_unit_id"], ["security_organization_unit.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("tenant_id", "user_id", "organization_unit_id"),
        sa.CheckConstraint("status IN ('active','suspended')", name="ck_security_user_org_status"),
    )
    op.create_index("ix_security_user_org_subject", "security_user_organization", ["tenant_id", "user_id", "status"])
    op.create_index("ix_security_user_org_unit", "security_user_organization", ["tenant_id", "organization_unit_id", "status"])

    op.create_table(
        "security_permission_group",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("organization_unit_id", sa.Uuid(), nullable=True),
        sa.Column("parent_group_id", sa.Uuid(), nullable=True),
        sa.Column("code", sa.String(128), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.String(1000), nullable=True),
        sa.Column("group_type", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["security_tenant.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_unit_id"], ["security_organization_unit.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["parent_group_id"], ["security_permission_group.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_security_group_tenant_code"),
        sa.CheckConstraint("group_type IN ('organization','function','project')", name="ck_security_group_type"),
        sa.CheckConstraint("status IN ('active','suspended')", name="ck_security_group_status"),
    )
    op.create_index("ix_security_group_tenant_status", "security_permission_group", ["tenant_id", "status"])
    op.create_index("ix_security_group_org_unit", "security_permission_group", ["tenant_id", "organization_unit_id"])

    op.create_table(
        "security_group_member",
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(128), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["security_tenant.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["group_id"], ["security_permission_group.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("tenant_id", "group_id", "user_id"),
        sa.CheckConstraint("status IN ('active','suspended')", name="ck_security_group_member_status"),
    )
    op.create_index("ix_security_group_member_user", "security_group_member", ["tenant_id", "user_id", "status"])
    op.create_index("ix_security_group_member_group", "security_group_member", ["tenant_id", "group_id", "status"])

    op.create_table(
        "security_group_role",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.String(128), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("role_id", sa.Uuid(), nullable=False),
        sa.Column("scope_type", sa.String(32), nullable=False),
        sa.Column("scope_id", sa.String(128), nullable=True),
        sa.Column("conditions", json_type, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["security_tenant.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["group_id"], ["security_permission_group.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["role_id"], ["security_role.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("tenant_id", "group_id", "role_id", "scope_type", "scope_id", name="uq_security_group_role_scope"),
        sa.CheckConstraint("scope_type IN ('tenant','organization_unit','group','resource')", name="ck_security_group_role_scope_type"),
    )
    op.create_index("ix_security_group_role_group", "security_group_role", ["tenant_id", "group_id"])
    op.create_index("ix_security_group_role_role", "security_group_role", ["tenant_id", "role_id"])

    permission_table = sa.table(
        "security_permission",
        sa.column("code", sa.String(160)), sa.column("description", sa.String(1000)),
        sa.column("resource_type", sa.String(64)), sa.column("action", sa.String(64)),
        sa.column("risk_level", sa.String(16)),
    )
    op.bulk_insert(permission_table, _permission_rows())

    role_table = sa.table(
        "security_role",
        sa.column("id", sa.Uuid()), sa.column("tenant_id", sa.String(128)),
        sa.column("code", sa.String(128)), sa.column("name", sa.String(255)),
        sa.column("enabled", sa.Boolean()),
    )
    role_names = {
        "platform_admin": "平台管理员", "tenant_admin": "租户管理员",
        "knowledge_base_admin": "知识库管理员", "knowledge_base_editor": "知识库编辑者",
        "knowledge_base_reader": "知识库阅读者", "knowledge_base_query_only": "知识库问答用户",
        "security_auditor": "安全审计员", "oncall_operator": "值班运检员",
    }
    op.bulk_insert(
        role_table,
        [
            {"id": role_id, "tenant_id": None, "code": code, "name": role_names[code], "enabled": True}
            for code, role_id in _ROLE_IDS.items()
        ],
    )

    role_permission_table = sa.table(
        "security_role_permission",
        sa.column("role_id", sa.Uuid()), sa.column("permission_code", sa.String(160)),
    )
    op.bulk_insert(
        role_permission_table,
        [
            {"role_id": _ROLE_IDS[role_code], "permission_code": permission_code}
            for role_code, permission_codes in _role_permissions().items()
            for permission_code in permission_codes
        ],
    )

    op.bulk_insert(
        sa.table(
            "security_organization_unit",
            sa.column("id", sa.Uuid()), sa.column("tenant_id", sa.String(128)),
            sa.column("parent_id", sa.Uuid()), sa.column("code", sa.String(128)),
            sa.column("name", sa.String(255)), sa.column("unit_type", sa.String(32)),
            sa.column("path", sa.String(2000)), sa.column("level", sa.Integer()),
            sa.column("status", sa.String(32)),
        ),
        [{
            "id": _DEV_ORG_ID, "tenant_id": "dev-tenant", "parent_id": None,
            "code": "dev", "name": "Development", "unit_type": "company",
            "path": "/dev", "level": 0, "status": "active",
        }],
    )
    op.bulk_insert(
        sa.table(
            "security_permission_group",
            sa.column("id", sa.Uuid()), sa.column("tenant_id", sa.String(128)),
            sa.column("organization_unit_id", sa.Uuid()), sa.column("parent_group_id", sa.Uuid()),
            sa.column("code", sa.String(128)), sa.column("name", sa.String(255)),
            sa.column("description", sa.String(1000)), sa.column("group_type", sa.String(32)),
            sa.column("status", sa.String(32)),
        ),
        [{
            "id": _LOCAL_GROUP_ID, "tenant_id": "dev-tenant", "organization_unit_id": _DEV_ORG_ID,
            "parent_group_id": None, "code": "local-developer", "name": "本地开发组",
            "description": "本地开发环境的默认权限组；后续由管理员绑定角色。",
            "group_type": "function", "status": "active",
        }],
    )
    op.bulk_insert(
        sa.table(
            "security_group_member",
            sa.column("tenant_id", sa.String(128)), sa.column("group_id", sa.Uuid()),
            sa.column("user_id", sa.String(128)), sa.column("status", sa.String(32)),
            sa.column("expires_at", sa.DateTime(timezone=True)),
        ),
        [{"tenant_id": "dev-tenant", "group_id": _LOCAL_GROUP_ID, "user_id": "dev-user", "status": "active", "expires_at": None}],
    )


def downgrade() -> None:
    for table in (
        "security_group_role", "security_group_member", "security_permission_group",
        "security_user_organization", "security_organization_unit",
    ):
        op.drop_table(table)
    # 只删除本迁移创建的全局角色及其权限绑定；业务环境若已修改角色，应先人工备份。
    op.execute(
        sa.text(
            "DELETE FROM security_role_permission WHERE role_id IN "
            "(:platform_admin, :tenant_admin, :kb_admin, :kb_editor, :kb_reader, :kb_query, :auditor, :oncall)"
        ).bindparams(**{
            "platform_admin": _ROLE_IDS["platform_admin"],
            "tenant_admin": _ROLE_IDS["tenant_admin"],
            "kb_admin": _ROLE_IDS["knowledge_base_admin"],
            "kb_editor": _ROLE_IDS["knowledge_base_editor"],
            "kb_reader": _ROLE_IDS["knowledge_base_reader"],
            "kb_query": _ROLE_IDS["knowledge_base_query_only"],
            "auditor": _ROLE_IDS["security_auditor"],
            "oncall": _ROLE_IDS["oncall_operator"],
        })
    )
    op.execute(
        sa.text(
            "DELETE FROM security_role WHERE id IN "
            "(:platform_admin, :tenant_admin, :kb_admin, :kb_editor, :kb_reader, :kb_query, :auditor, :oncall)"
        ).bindparams(**{
            "platform_admin": _ROLE_IDS["platform_admin"],
            "tenant_admin": _ROLE_IDS["tenant_admin"],
            "kb_admin": _ROLE_IDS["knowledge_base_admin"],
            "kb_editor": _ROLE_IDS["knowledge_base_editor"],
            "kb_reader": _ROLE_IDS["knowledge_base_reader"],
            "kb_query": _ROLE_IDS["knowledge_base_query_only"],
            "auditor": _ROLE_IDS["security_auditor"],
            "oncall": _ROLE_IDS["oncall_operator"],
        })
    )
