"""Phase 14.4 Policy Engine 安全决策测试。"""

from app.security.context import AuthenticationContext, ResourceScope, SecurityContext, SecurityContextSource
from app.security.policy import PolicyEffect, ResourceDescriptor, RiskLevel, SecurityPolicyEngine


def _context() -> SecurityContext:
    return SecurityContext(
        user_id="u1",
        tenant_id="t1",
        request_id="r1",
        permissions=frozenset({"tool.read", "batch.execute"}),
        resource_scope=ResourceScope(
            department_ids=frozenset({"finance"}),
            classifications=frozenset({"public", "internal"}),
        ),
        authentication=AuthenticationContext(source=SecurityContextSource.DEVELOPMENT),
    )


def test_policy_default_denies_missing_permission() -> None:
    decision = SecurityPolicyEngine().authorize(
        context=_context(), action="delete", required_permission="data.delete",
        resource=ResourceDescriptor(resource_type="dataset", resource_id="d1", tenant_id="t1"),
    )
    assert decision.effect == PolicyEffect.DENY
    assert decision.reason_code == "PERMISSION_MISSING"


def test_policy_denies_cross_tenant_before_permission() -> None:
    decision = SecurityPolicyEngine().authorize(
        context=_context(), action="read", required_permission="tool.read",
        resource=ResourceDescriptor(resource_type="tool", resource_id="x", tenant_id="t2"),
    )
    assert decision.effect == PolicyEffect.DENY
    assert decision.reason_code == "CROSS_TENANT_ACCESS_DENIED"


def test_high_risk_operation_requires_approval() -> None:
    decision = SecurityPolicyEngine().authorize(
        context=_context(), action="execute", required_permission="batch.execute",
        risk_level=RiskLevel.HIGH,
        resource=ResourceDescriptor(resource_type="tool", resource_id="batch", tenant_id="t1"),
    )
    assert decision.effect == PolicyEffect.REQUIRE_APPROVAL


def test_abac_department_scope_is_enforced() -> None:
    decision = SecurityPolicyEngine().authorize(
        context=_context(), action="read", required_permission="tool.read",
        resource=ResourceDescriptor(
            resource_type="dataset", resource_id="d1", tenant_id="t1", department_id="hr"
        ),
    )
    assert decision.reason_code == "DEPARTMENT_SCOPE_DENIED"
