"""Tool 调用的统一授权、风险、输入与输出安全检查。"""

import json
from typing import Any

from app.security.policy import ResourceDescriptor, RiskLevel, SecurityPolicyEngine
from app.security.prompt import ContentTrustLevel, PromptInjectionDetector, UntrustedContent
from app.security.sensitive import SensitiveDataScanner
from app.tools.exceptions import ToolApprovalRequiredError, ToolPermissionError, ToolSecurityError
from app.tools.types import ToolDefinition, ToolExecutionContext


class ToolSecurityGuard:
    def __init__(
        self,
        *,
        policy_engine: SecurityPolicyEngine | None = None,
        sensitive: SensitiveDataScanner | None = None,
        prompt_detector: PromptInjectionDetector | None = None,
    ) -> None:
        self.policy_engine = policy_engine or SecurityPolicyEngine()
        self.sensitive = sensitive or SensitiveDataScanner()
        self.prompt_detector = prompt_detector or PromptInjectionDetector()

    def validate_call(
        self, *, tool: ToolDefinition, arguments: dict[str, Any], context: ToolExecutionContext
    ) -> None:
        """在业务 handler 前执行；模型提出调用不等于获得执行权限。"""

        encoded = json.dumps(arguments, ensure_ascii=False, default=str)
        if self.sensitive.scan(encoded).blocked:
            raise ToolSecurityError("Tool arguments contain credentials or secrets")
        security = context.security_context
        if tool.required_permissions:
            if security is None:
                raise ToolPermissionError("Trusted security context is required")
            risk = RiskLevel(tool.risk_level)
            for permission in sorted(tool.required_permissions):
                decision = self.policy_engine.authorize(
                    context=security,
                    action="execute",
                    resource=ResourceDescriptor(
                        resource_type="tool", resource_id=tool.name,
                        tenant_id=security.tenant_id,
                    ),
                    required_permission=permission,
                    risk_level=risk,
                    requires_approval=tool.requires_approval,
                )
                if decision.requires_approval:
                    raise ToolApprovalRequiredError(
                        f"Tool requires human approval: {tool.name}"
                    )
                if not decision.allowed:
                    raise ToolPermissionError(f"Tool permission denied: {tool.name}")

    def sanitize_output(self, *, tool: ToolDefinition, value: Any) -> Any:
        """Tool Output 始终作为不可信数据；高风险注入阻断，PII 统一脱敏。"""

        if isinstance(value, dict):
            return {key: self.sanitize_output(tool=tool, value=item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.sanitize_output(tool=tool, value=item) for item in value]
        if not isinstance(value, str):
            return value
        envelope = UntrustedContent.wrap(
            value,
            trust_level=ContentTrustLevel.TOOL_UNTRUSTED,
            source_type="tool_output",
            source_id=tool.name,
        )
        detection = self.prompt_detector.detect(envelope)
        if detection.should_block:
            raise ToolSecurityError("Tool output failed content security checks")
        return self.sensitive.scan(value).masked_text
