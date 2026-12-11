"""安全审计脱敏、租户隔离和 Hash Chain 完整性测试。"""

from sqlalchemy import update

from app.models.security import SecurityAuditLog, SecurityTenant
from app.security.audit import SecurityAuditService
from app.security.context import (
    AuthenticationContext,
    SecurityContext,
    SecurityContextSource,
)


def _context(tenant_id: str = "tenant-a") -> SecurityContext:
    return SecurityContext(
        user_id="user-a",
        tenant_id=tenant_id,
        request_id="request-a",
        trace_id="trace-a",
        authentication=AuthenticationContext(
            source=SecurityContextSource.BACKGROUND_TASK
        ),
    )


async def test_audit_masks_secrets_and_builds_verifiable_hash_chain(db_session):
    db_session.add(SecurityTenant(id="tenant-a", name="Tenant A", status="active"))
    await db_session.flush()
    service = SecurityAuditService(db_session)
    first = await service.append(
        context=_context(),
        action="tool.execute",
        resource_type="tool",
        decision="deny",
        risk_level="high",
        reason_code="SECRET_BLOCKED",
        event_data={"nested": {"credential": "api_key=very-secret-value"}},
    )
    second = await service.append(
        context=_context(),
        action="rag.read",
        resource_type="knowledge_base",
        decision="allow",
        risk_level="low",
        reason_code="AUTHORIZED",
    )
    await db_session.commit()

    assert "very-secret-value" not in str(first.event_data)
    assert "[REDACTED:API_SECRET]" in str(first.event_data)
    assert second.previous_hash == first.event_hash
    assert await service.verify_chain("tenant-a") is True


async def test_audit_chain_detects_database_tampering(db_session):
    db_session.add(SecurityTenant(id="tenant-a", name="Tenant A", status="active"))
    await db_session.flush()
    service = SecurityAuditService(db_session)
    item = await service.append(
        context=_context(),
        action="security.authorize",
        resource_type="tool",
        decision="deny",
        risk_level="medium",
        reason_code="PERMISSION_MISSING",
    )
    await db_session.commit()
    await db_session.execute(
        update(SecurityAuditLog)
        .where(SecurityAuditLog.id == item.id)
        .values(reason_code="TAMPERED")
    )
    await db_session.commit()

    assert await service.verify_chain("tenant-a") is False


async def test_audit_query_is_tenant_scoped(db_session):
    db_session.add_all(
        [
            SecurityTenant(id="tenant-a", name="Tenant A", status="active"),
            SecurityTenant(id="tenant-b", name="Tenant B", status="active"),
        ]
    )
    await db_session.flush()
    service = SecurityAuditService(db_session)
    for tenant in ("tenant-a", "tenant-b"):
        await service.append(
            context=_context(tenant),
            action="resource.read",
            resource_type="document",
            decision="allow",
            risk_level="low",
            reason_code="AUTHORIZED",
        )
    await db_session.commit()

    rows = await service.list_for_tenant("tenant-a")
    assert len(rows) == 1
    assert rows[0].tenant_id == "tenant-a"
