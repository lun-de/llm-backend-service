"""为本地 dev-user 绑定平台管理员角色。

仅作用于 dev-tenant 的 local-developer 组，方便本地联调所有系统、知识库、
安全治理和错误事件能力；不影响生产租户或其他权限组。
"""

from alembic import op
import sqlalchemy as sa


revision = "0022_dev_user_platform_admin"
down_revision = "0021_error_review_permission"
branch_labels = None
depends_on = None


_TENANT_ID = "dev-tenant"
_LOCAL_GROUP_ID = "c6cfccc9-eac4-44b4-bc09-461b79e7d0ba"
_PLATFORM_ADMIN_ROLE_ID = "b875230d-86e0-4a42-aeed-8ef5284343b4"


def upgrade() -> None:
    """给本地开发组增加 platform_admin，并刷新授权缓存版本。"""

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
            role_id=_PLATFORM_ADMIN_ROLE_ID,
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
    """移除本迁移增加的平台管理员绑定。"""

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
            role_id=_PLATFORM_ADMIN_ROLE_ID,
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
