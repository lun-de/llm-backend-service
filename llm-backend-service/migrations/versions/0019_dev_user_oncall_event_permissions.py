"""为本地开发用户补齐错误事件运维权限。

``dev-user`` 通过 ``local-developer`` 权限组登录本地控制台。该权限组
原本只绑定 ``tenant_admin``，而事件查询、更新和关闭属于独立的
``oncall_operator`` 角色，所以前端虽然能看到事件列表，但关闭请求会被
后端的数据库授权链拒绝。

本迁移只给本地开发租户的本地开发组增加 ``oncall_operator``，不会改变
生产租户或其他权限组的授权模型。
"""

from alembic import op
import sqlalchemy as sa


revision = "0019_dev_oncall_permissions"
down_revision = "0018_security_group_acl_auth"
branch_labels = None
depends_on = None


_TENANT_ID = "dev-tenant"
_LOCAL_GROUP_ID = "c6cfccc9-eac4-44b4-bc09-461b79e7d0ba"
_ONCALL_ROLE_ID = "6ae8add1-1de3-4882-9bdf-8d8a0d194974"


def upgrade() -> None:
    """将值班运检角色绑定到本地开发权限组，并刷新授权缓存版本。"""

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
            role_id=_ONCALL_ROLE_ID,
        )
    )
    # policy_version 是 AuthorizationService 缓存键的一部分；即使服务未重启，
    # 也必须让已经缓存的 dev-user 权限快照立即失效。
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
    """移除本迁移创建的本地值班角色绑定。"""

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
            role_id=_ONCALL_ROLE_ID,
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
