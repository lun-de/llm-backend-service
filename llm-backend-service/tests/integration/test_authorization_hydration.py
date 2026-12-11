"""数据库权威 Membership/RBAC 加载与策略版本缓存失效测试。"""

from uuid import uuid4

from sqlalchemy import update

from app.models.security import (
    SecurityPermission,
    SecurityRole,
    SecurityRolePermission,
    SecurityTenant,
    SecurityTenantMembership,
    SecurityUserRole,
)
from app.security.authorization import AuthorizationService
from app.security.context import (
    AuthenticationContext,
    SecurityContext,
    SecurityContextSource,
)


async def test_authorization_uses_database_not_untrusted_context_claims(db_session):
    role_id = uuid4()
    db_session.add_all(
        [
            SecurityTenant(
                id="tenant-a", name="Tenant A", status="active", policy_version=1
            ),
            SecurityTenantMembership(
                tenant_id="tenant-a",
                user_id="user-a",
                department_ids=["finance"],
                status="active",
            ),
            SecurityRole(
                id=role_id,
                tenant_id="tenant-a",
                code="analyst",
                name="Analyst",
                enabled=True,
            ),
            SecurityPermission(
                code="report.read",
                description="Read reports",
                resource_type="report",
                action="read",
                risk_level="low",
            ),
            SecurityRolePermission(
                role_id=role_id, permission_code="report.read"
            ),
            SecurityUserRole(
                tenant_id="tenant-a", user_id="user-a", role_id=role_id
            ),
        ]
    )
    await db_session.commit()
    untrusted = SecurityContext(
        user_id="user-a",
        tenant_id="tenant-a",
        request_id="request-a",
        roles=frozenset({"fake-admin"}),
        permissions=frozenset({"admin.all"}),
        authentication=AuthenticationContext(
            source=SecurityContextSource.SIGNED_BEARER
        ),
    )

    hydrated = await AuthorizationService(db_session).hydrate(untrusted)
    assert hydrated.roles == frozenset({"analyst"})
    assert hydrated.permissions == frozenset({"report.read"})
    assert hydrated.resource_scope.department_ids == frozenset({"finance"})
    assert "admin.all" not in hydrated.permissions

    await db_session.execute(
        update(SecurityTenant)
        .where(SecurityTenant.id == "tenant-a")
        .values(policy_version=2)
    )
    await db_session.commit()
    refreshed = await AuthorizationService(db_session).hydrate(untrusted)
    assert refreshed.policy_version == 2
