"""确定性 Policy Engine：显式拒绝优先，默认拒绝。"""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.security.context import SecurityContext


class PolicyEffect(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ResourceDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    resource_type: str = Field(min_length=1, max_length=64)
    resource_id: str | None = Field(default=None, max_length=128)
    tenant_id: str = Field(min_length=1, max_length=128)
    owner_id: str | None = Field(default=None, max_length=128)
    department_id: str | None = Field(default=None, max_length=128)
    classification: str = Field(default="internal", max_length=64)
    attributes: dict[str, Any] = Field(default_factory=dict)


class PolicyDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    effect: PolicyEffect
    risk_level: RiskLevel = RiskLevel.LOW
    reason_code: str
    policy_id: str | None = None
    matched_rules: tuple[str, ...] = ()
    obligations: tuple[str, ...] = ()

    @property
    def allowed(self) -> bool:
        return self.effect == PolicyEffect.ALLOW

    @property
    def requires_approval(self) -> bool:
        return self.effect == PolicyEffect.REQUIRE_APPROVAL


class SecurityPolicyEngine:
    """不调用 LLM 的确定性授权决策器。"""

    def authorize(
        self,
        *,
        context: SecurityContext,
        action: str,
        resource: ResourceDescriptor,
        required_permission: str,
        risk_level: RiskLevel = RiskLevel.LOW,
        requires_approval: bool = False,
    ) -> PolicyDecision:
        if resource.tenant_id != context.tenant_id:
            return PolicyDecision(
                effect=PolicyEffect.DENY,
                risk_level=RiskLevel.CRITICAL,
                reason_code="CROSS_TENANT_ACCESS_DENIED",
                matched_rules=("tenant_boundary",),
            )
        if required_permission not in context.permissions:
            return PolicyDecision(
                effect=PolicyEffect.DENY,
                risk_level=risk_level,
                reason_code="PERMISSION_MISSING",
                matched_rules=("rbac",),
            )
        if resource.department_id and (
            resource.department_id not in context.resource_scope.department_ids
        ):
            return PolicyDecision(
                effect=PolicyEffect.DENY,
                risk_level=risk_level,
                reason_code="DEPARTMENT_SCOPE_DENIED",
                matched_rules=("abac.department",),
            )
        if resource.classification not in context.resource_scope.classifications:
            return PolicyDecision(
                effect=PolicyEffect.DENY,
                risk_level=risk_level,
                reason_code="CLASSIFICATION_SCOPE_DENIED",
                matched_rules=("abac.classification",),
            )
        if context.resource_scope.resource_ids and resource.resource_id not in (
            context.resource_scope.resource_ids
        ):
            return PolicyDecision(
                effect=PolicyEffect.DENY,
                risk_level=risk_level,
                reason_code="RESOURCE_SCOPE_DENIED",
                matched_rules=("abac.resource_scope",),
            )
        if requires_approval or risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}:
            return PolicyDecision(
                effect=PolicyEffect.REQUIRE_APPROVAL,
                risk_level=risk_level,
                reason_code="APPROVAL_REQUIRED",
                matched_rules=("risk",),
                obligations=("human_approval", "reauthorize_before_execute"),
            )
        return PolicyDecision(
            effect=PolicyEffect.ALLOW,
            risk_level=risk_level,
            reason_code="AUTHORIZED",
            matched_rules=("tenant_boundary", "rbac", "abac"),
        )

    def check_permission(self, context: SecurityContext, permission: str) -> bool:
        return permission in context.permissions
