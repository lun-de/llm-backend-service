"""补齐错误签名人工审核权限。"""

from alembic import op
import sqlalchemy as sa


revision = "0021_error_review_permission"
down_revision = "0020_security_console_perms"
branch_labels = None
depends_on = None


_PERMISSION = ("error:review", "审核错误签名", "error", "review", "high")
_ROLE_IDS = (
    "b875230d-86e0-4a42-aeed-8ef5284343b4",  # platform_admin
    "01fc0941-9499-4acc-9726-3d1361ddb756",  # tenant_admin
    "6ae8add1-1de3-4882-9bdf-8d8a0d194974",  # oncall_operator
)


def upgrade() -> None:
    """让值班运检员可以审核 PENDING 错误签名。"""

    code, description, resource_type, action, risk_level = _PERMISSION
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
    for role_id in _ROLE_IDS:
        op.execute(
            sa.text(
                """
                INSERT INTO security_role_permission (role_id, permission_code)
                VALUES (CAST(:role_id AS uuid), :permission_code)
                ON CONFLICT (role_id, permission_code) DO NOTHING
                """
            ).bindparams(role_id=role_id, permission_code=code)
        )
    op.execute(
        sa.text(
            """
            UPDATE security_tenant
               SET policy_version = policy_version + 1,
                   updated_at = NOW()
             WHERE id = 'dev-tenant'
            """
        )
    )


def downgrade() -> None:
    """移除本迁移增加的错误签名审核权限。"""

    for role_id in _ROLE_IDS:
        op.execute(
            sa.text(
                """
                DELETE FROM security_role_permission
                 WHERE role_id = CAST(:role_id AS uuid)
                   AND permission_code = 'error:review'
                """
            ).bindparams(role_id=role_id)
        )
    op.execute(sa.text("DELETE FROM security_permission WHERE code = 'error:review'"))
    op.execute(
        sa.text(
            """
            UPDATE security_tenant
               SET policy_version = policy_version + 1,
                   updated_at = NOW()
             WHERE id = 'dev-tenant'
            """
        )
    )
