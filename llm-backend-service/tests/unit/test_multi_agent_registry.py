"""Phase 13.3 Agent Definition、Schema 和 Capability Registry 测试。"""

from dataclasses import replace

import pytest
from pydantic import BaseModel, ValidationError

from app.multi_agent import (
    AgentAlreadyRegisteredError,
    AgentDefinition,
    AgentLifecycleStatus,
    AgentPermissionContext,
    AgentRegistrationError,
    AgentRegistry,
    AgentSchemaRegistry,
)
from app.multi_agent.registry import build_agent_registry
from app.tools.factory import get_tool_registry


class InputModel(BaseModel):
    objective: str


class OutputModel(BaseModel):
    answer: str


def _schemas() -> AgentSchemaRegistry:
    registry = AgentSchemaRegistry()
    registry.register("test.input.v1", InputModel)
    registry.register("test.output.v1", OutputModel)
    return registry


def _definition(
    agent_id: str = "test_agent",
    *,
    enabled: bool = True,
    capabilities: frozenset[str] = frozenset({"research"}),
) -> AgentDefinition:
    return AgentDefinition(
        agent_id=agent_id,
        version="1.0",
        agent_name="测试 Agent",
        description="用于验证 Registry 行为",
        role="researcher",
        capabilities=capabilities,
        input_schema="test.input.v1",
        output_schema="test.output.v1",
        enabled=enabled,
        max_execution_time=30,
        max_steps=3,
    )


def test_agent_registration_lookup_and_freeze() -> None:
    registry = AgentRegistry(_schemas())
    definition = registry.register(_definition(), default=True)

    assert registry.get("test_agent") is definition
    assert registry.get("test_agent", "1.0") is definition
    registry.freeze()
    assert registry.frozen is True
    assert registry.schemas.frozen is True
    with pytest.raises(RuntimeError, match="frozen"):
        registry.register(_definition("other_agent"))


def test_duplicate_agent_registration_is_rejected() -> None:
    registry = AgentRegistry(_schemas())
    registry.register(_definition())
    with pytest.raises(AgentAlreadyRegisteredError):
        registry.register(_definition())


def test_registration_rejects_unknown_schema_and_tool() -> None:
    registry = AgentRegistry(_schemas(), tool_registry=get_tool_registry())
    unknown_schema = replace(_definition(), input_schema="missing.input.v1")
    with pytest.raises(AgentRegistrationError, match="not registered"):
        registry.register(unknown_schema)

    unknown_tool = AgentDefinition(
        agent_id="tool_agent",
        version="1.0",
        agent_name="工具 Agent",
        description="引用不存在工具",
        role="worker",
        capabilities=frozenset({"research"}),
        input_schema="test.input.v1",
        output_schema="test.output.v1",
        allowed_tools=frozenset({"missing_tool"}),
    )
    with pytest.raises(AgentRegistrationError, match="missing_tool"):
        registry.register(unknown_tool)


def test_disable_enable_and_health_availability_after_freeze() -> None:
    registry = AgentRegistry(_schemas())
    registry.register(_definition(), default=True)
    registry.freeze()

    assert registry.availability("test_agent").status == AgentLifecycleStatus.READY
    assert (
        registry.set_enabled("test_agent", False).status
        == AgentLifecycleStatus.DISABLED
    )
    assert registry.find_by_capability("research") == ()
    registry.set_enabled("test_agent", True)
    unavailable = registry.set_availability(
        "test_agent", False, reason="model endpoint is offline"
    )
    assert unavailable.status == AgentLifecycleStatus.UNAVAILABLE
    assert unavailable.reason == "model endpoint is offline"
    registry.set_availability("test_agent", True)
    assert registry.availability("test_agent").available is True


def test_capability_query_filters_status_and_permission_fail_closed() -> None:
    class UserPolicy:
        def is_allowed(self, context: AgentPermissionContext) -> bool:
            return "analyst" in context.roles

    class BrokenPolicy:
        def is_allowed(self, context: AgentPermissionContext) -> bool:
            raise RuntimeError("policy backend failed")

    schemas = _schemas()
    registry = AgentRegistry(schemas)
    registry.register(_definition("public_agent"))
    registry.register(
        replace(_definition("protected_agent"), permission_policy=UserPolicy())
    )
    registry.register(
        replace(_definition("broken_agent"), permission_policy=BrokenPolicy())
    )
    registry.freeze()

    anonymous = registry.find_by_capability("research")
    assert [item.agent_id for item in anonymous] == ["public_agent"]
    analyst = registry.find_by_capability(
        "research",
        permission_context=AgentPermissionContext(
            user_id="user-1", roles=frozenset({"analyst"})
        ),
    )
    assert [item.agent_id for item in analyst] == [
        "protected_agent",
        "public_agent",
    ]


def test_schema_registry_validates_payload_and_is_frozen_with_agent_registry() -> None:
    schemas = _schemas()
    registry = AgentRegistry(schemas)
    registry.register(_definition())
    registry.freeze()

    parsed = schemas.validate("test.input.v1", {"objective": "核对账单"})
    assert isinstance(parsed, InputModel)
    with pytest.raises(ValidationError):
        schemas.validate("test.input.v1", {})
    with pytest.raises(RuntimeError, match="frozen"):
        schemas.register("test.other.v1", InputModel)


def test_builtin_registry_registers_multiple_decoupled_agents() -> None:
    registry = build_agent_registry(get_tool_registry())

    assert registry.frozen is True
    assert len(registry.list()) == 7
    assert [
        item.agent_id for item in registry.find_by_capability("reconciliation")
    ] == ["reconciliation_analyst"]
    assert registry.get("knowledge_researcher").allowed_tools == frozenset(
        {"knowledge_search"}
    )
