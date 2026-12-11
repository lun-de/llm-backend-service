"""基于 Capability、权限和可用性的确定性 Agent Selector。"""

from app.multi_agent.core import AgentDefinition, AgentPermissionContext
from app.multi_agent.registry import AgentRegistry


class AgentSelectionError(LookupError):
    pass


class AgentSelector:
    def __init__(self, registry: AgentRegistry) -> None:
        self.registry = registry

    def select(
        self, capability: str, *, permission_context: AgentPermissionContext
    ) -> AgentDefinition:
        candidates = self.registry.find_by_capability(
            capability, permission_context=permission_context
        )
        if not candidates:
            raise AgentSelectionError(
                f"No available and permitted agent provides capability: {capability}"
            )
        # 选择规则确定且稳定；未来可插入负载策略，但 LLM 建议不能绕过过滤结果。
        return sorted(candidates, key=lambda item: (item.agent_id, item.version))[0]

