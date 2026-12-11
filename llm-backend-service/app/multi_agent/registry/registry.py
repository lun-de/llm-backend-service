"""Agent Definition 与 Capability Registry。"""

from dataclasses import dataclass

from app.multi_agent.core import (
    AgentAvailability,
    AgentDefinition,
    AgentLifecycleStatus,
    AgentPermissionContext,
)
from app.multi_agent.registry.schema_registry import AgentSchemaRegistry
from app.tools.registry import ToolRegistry


class AgentAlreadyRegisteredError(ValueError):
    """相同 Agent ID 和版本被重复注册。"""


class AgentNotRegisteredError(LookupError):
    """Agent ID 或版本不存在。"""


class AgentRegistrationError(ValueError):
    """Agent 引用了不存在的 Schema、Tool 等依赖。"""


@dataclass(slots=True)
class _OperationalState:
    """Definition 之外可安全变化的运行状态。"""

    enabled: bool
    healthy: bool = True
    reason: str | None = None


class AgentRegistry:
    """按 ID/版本和 Capability 查询 Agent 的进程级注册表。

    `freeze()` 只冻结 Definition 集合，确保 Supervisor 运行时看到稳定目录；运维层仍可
    启停 Agent 或更新健康状态，但不能修改 Definition 的工具和权限配置。
    """

    def __init__(
        self,
        schema_registry: AgentSchemaRegistry,
        *,
        tool_registry: ToolRegistry | None = None,
    ) -> None:
        self._schema_registry = schema_registry
        self._tool_registry = tool_registry
        self._definitions: dict[tuple[str, str], AgentDefinition] = {}
        self._defaults: dict[str, str] = {}
        self._states: dict[tuple[str, str], _OperationalState] = {}
        self._frozen = False

    @property
    def frozen(self) -> bool:
        return self._frozen

    @property
    def schemas(self) -> AgentSchemaRegistry:
        return self._schema_registry

    def register(
        self, definition: AgentDefinition, *, default: bool = False
    ) -> AgentDefinition:
        """校验依赖并注册不可变 Definition。"""

        if self._frozen:
            raise RuntimeError("agent registry is frozen")
        if definition.key in self._definitions:
            raise AgentAlreadyRegisteredError(
                f"Agent is already registered: {definition.agent_id}:{definition.version}"
            )
        if default and definition.agent_id in self._defaults:
            raise AgentAlreadyRegisteredError(
                f"Agent default version already exists: {definition.agent_id}"
            )
        try:
            self._schema_registry.get(definition.input_schema)
            self._schema_registry.get(definition.output_schema)
        except LookupError as exc:
            raise AgentRegistrationError(str(exc)) from exc
        if self._tool_registry is not None:
            registered_tools = {tool.name for tool in self._tool_registry.list()}
            missing_tools = sorted(definition.allowed_tools - registered_tools)
            if missing_tools:
                raise AgentRegistrationError(
                    "Agent references unregistered tools: " + ", ".join(missing_tools)
                )
        self._definitions[definition.key] = definition
        self._states[definition.key] = _OperationalState(enabled=definition.enabled)
        if default:
            self._defaults[definition.agent_id] = definition.version
        return definition

    def freeze(self) -> None:
        if not self._definitions:
            raise RuntimeError("cannot freeze an empty agent registry")
        if not self._schema_registry.frozen:
            self._schema_registry.freeze()
        self._frozen = True

    def get(self, agent_id: str, version: str | None = None) -> AgentDefinition:
        """按稳定 ID 读取定义；未指定版本时使用默认或唯一版本。"""

        resolved_version = version or self._defaults.get(agent_id)
        if resolved_version is None:
            versions = [key[1] for key in self._definitions if key[0] == agent_id]
            if len(versions) == 1:
                resolved_version = versions[0]
        if resolved_version is None:
            raise AgentNotRegisteredError(
                f"Agent version is required or no default exists: {agent_id}"
            )
        try:
            return self._definitions[(agent_id, resolved_version)]
        except KeyError as exc:
            raise AgentNotRegisteredError(
                f"Agent is not registered: {agent_id}:{resolved_version}"
            ) from exc

    def list(self) -> tuple[AgentDefinition, ...]:
        return tuple(self._definitions[key] for key in sorted(self._definitions))

    def set_enabled(
        self, agent_id: str, enabled: bool, *, version: str | None = None
    ) -> AgentAvailability:
        """启用或禁用一个已注册版本，不改变其 Definition。"""

        definition = self.get(agent_id, version)
        state = self._states[definition.key]
        state.enabled = enabled
        return self.availability(agent_id, definition.version)

    def set_availability(
        self,
        agent_id: str,
        available: bool,
        *,
        reason: str | None = None,
        version: str | None = None,
    ) -> AgentAvailability:
        """由受信健康检查更新运行可用性，LLM 无权调用此方法。"""

        definition = self.get(agent_id, version)
        state = self._states[definition.key]
        state.healthy = available
        state.reason = None if available else (reason or "agent dependency is unavailable")
        return self.availability(agent_id, definition.version)

    def availability(
        self, agent_id: str, version: str | None = None
    ) -> AgentAvailability:
        definition = self.get(agent_id, version)
        state = self._states[definition.key]
        if not state.enabled:
            status = AgentLifecycleStatus.DISABLED
            reason = "agent is disabled"
        elif not state.healthy:
            status = AgentLifecycleStatus.UNAVAILABLE
            reason = state.reason
        else:
            status = AgentLifecycleStatus.READY
            reason = None
        return AgentAvailability(
            agent_id=definition.agent_id,
            version=definition.version,
            status=status,
            reason=reason,
        )

    def find_by_capability(
        self,
        capability: str,
        *,
        permission_context: AgentPermissionContext | None = None,
        include_unavailable: bool = False,
    ) -> tuple[AgentDefinition, ...]:
        """查询满足 Capability、运行状态和权限策略的候选 Agent。"""

        candidates: list[AgentDefinition] = []
        for definition in self.list():
            if capability not in definition.capabilities:
                continue
            if not include_unavailable and not self.availability(
                definition.agent_id, definition.version
            ).available:
                continue
            try:
                permitted = definition.is_allowed(permission_context)
            except Exception:
                # 动态权限策略异常必须 fail closed，不能把 Agent 暴露给 Supervisor。
                permitted = False
            if permitted:
                candidates.append(definition)
        return tuple(candidates)

