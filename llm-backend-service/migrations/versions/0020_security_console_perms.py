"""补齐安全控制台权限，并为本地开发组绑定审计角色。"""

from alembic import op
import sqlalchemy as sa


revision = "0020_security_console_perms"
down_revision = "0019_dev_oncall_permissions"
branch_labels = None
depends_on = None


_TENANT_ID = "dev-tenant"
_LOCAL_GROUP_ID = "c6cfccc9-eac4-44b4-bc09-461b79e7d0ba"
_PLATFORM_ADMIN_ROLE_ID = "b875230d-86e0-4a42-aeed-8ef5284343b4"
_TENANT_ADMIN_ROLE_ID = "01fc0941-9499-4acc-9726-3d1361ddb756"
_SECURITY_AUDITOR_ROLE_ID = "45cbe112-20e9-41f7-a18e-9355ab026c92"

_PERMISSIONS = (
    ("security.policy.read", "查看安全策略", "security_policy", "read", "medium"),
    ("security.policy.write", "维护安全策略", "security_policy", "write", "critical"),
    ("security.approval.read", "查看安全审批记录", "security_approval", "read", "medium"),
)


def upgrade() -> None:
    """让本地开发控制台可完整查看安全模块并维护租户策略。"""

    permission_table = sa.table(
        "security_permission",
        sa.column("code", sa.String(160)),
        sa.column("description", sa.String(1000)),
        sa.column("resource_type", sa.String(64)),
        sa.column("action", sa.String(64)),
        sa.column("risk_level", sa.String(16)),
    )
    # 0017 已经执行过的环境需要显式回填；新环境则由 0017 同步创建。
    for code, description, resource_type, action, risk_level in _PERMISSIONS:
        op.execute(
            sa.text(
                """
                INSERT INTO security_permission
                    (code, description, resource_type, action, risk_level)
                VALUES (:code, :description, :resource_type, :action, :risk_level)
                ON CONFLICT (code) DO NOTHING
                """
            ).bindparams(
                code=code,
                description=description,
                resource_type=resource_type,
                action=action,
                risk_level=risk_level,
            )
        )

    role_permission_table = sa.table(
        "security_role_permission",
        sa.column("role_id", sa.Uuid()),
        sa.column("permission_code", sa.String(160)),
    )
    role_ids = (
        _PLATFORM_ADMIN_ROLE_ID,
        _TENANT_ADMIN_ROLE_ID,
        _SECURITY_AUDITOR_ROLE_ID,
    )
    for role_id in role_ids:
        for code, *_ in _PERMISSIONS:
            op.execute(
                sa.text(
                    """
                    INSERT INTO security_role_permission (role_id, permission_code)
                    VALUES (CAST(:role_id AS uuid), :permission_code)
                    ON CONFLICT (role_id, permission_code) DO NOTHING
                    """
                ).bindparams(role_id=role_id, permission_code=code)
            )

    # 审计和安全事件是只读角色，单独绑定 security_auditor，避免把高风险
    # 策略写权限混入审计职责；tenant_admin 仍负责策略维护。
    op.execute(
        sa.text(
            """
            INSERT INTO security_group_role
                (id, tenant_id, group_id, role_id, scope_type, scope_id, conditions)
            VALUES
                (gen_random_uuid(), :tenant_id, CAST(:group_id AS uuid),
                 CAST(:role_id AS uuid), 'tenant', NULL, '{}'::jsonb)
            ON CONFLICT (tenant_id, group_id, role_id, scope_type, scope_id)
            DO NOTHING
            """
        ).bindparams(
            tenant_id=_TENANT_ID,
            group_id=_LOCAL_GROUP_ID,
            role_id=_SECURITY_AUDITOR_ROLE_ID,
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE security_tenant
               SET policy_version = policy_version + 1,
                   updated_at = NOW()
             WHERE id = :tenant_id
            """
        ).bindparams(tenant_id=_TENANT_ID)
    )


def downgrade() -> None:
    """回滚本迁移添加的控制台权限和本地审计角色绑定。"""

    op.execute(
        sa.text(
            """
            DELETE FROM security_group_role
             WHERE tenant_id = :tenant_id
               AND group_id = CAST(:group_id AS uuid)
               AND role_id = CAST(:role_id AS uuid)
               AND scope_type = 'tenant'
               AND scope_id IS NULL
            """
        ).bindparams(
            tenant_id=_TENANT_ID,
            group_id=_LOCAL_GROUP_ID,
            role_id=_SECURITY_AUDITOR_ROLE_ID,
        )
    )
    for role_id in (
        _PLATFORM_ADMIN_ROLE_ID,
        _TENANT_ADMIN_ROLE_ID,
        _SECURITY_AUDITOR_ROLE_ID,
    ):
        for code, *_ in _PERMISSIONS:
            op.execute(
                sa.text(
                    """
                    DELETE FROM security_role_permission
                     WHERE role_id = CAST(:role_id AS uuid)
                       AND permission_code = :permission_code
                    """
                ).bindparams(role_id=role_id, permission_code=code)
            )
    op.execute(
        sa.text(
            "DELETE FROM security_permission WHERE code IN ('security.policy.read', 'security.policy.write', 'security.approval.read')"
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE security_tenant
               SET policy_version = policy_version + 1,
                   updated_at = NOW()
             WHERE id = :tenant_id
            """
        ).bindparams(tenant_id=_TENANT_ID)
    )
