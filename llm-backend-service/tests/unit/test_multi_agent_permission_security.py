"""子 Agent 权限必须是父权限的子集。"""

from app.multi_agent.core import AgentDefinition, AgentPermissionContext
from app.security.context import (
    AuthenticationContext,
    SecurityContext,
    SecurityContextSource,
)


def _definition() -> AgentDefinition:
    return AgentDefinition(
        agent_id="restricted_agent",
        version="1.0",
        agent_name="受限 Agent",
        description="用于验证权限继承",
        role="worker",
        capabilities=frozenset({"analysis"}),
        input_schema="input.v1",
        output_schema="output.v1",
        required_permissions=frozenset({"report.read"}),
    )


def test_registry_permission_check_fails_closed_when_parent_lacks_permission():
    context = AgentPermissionContext(
        user_id="user-a",
        tenant_id="tenant-a",
        permissions=frozenset({"report.write"}),
    )
    assert _definition().is_allowed(context) is False


def test_child_context_cannot_gain_permission_not_owned_by_parent():
    parent = SecurityContext(
        user_id="user-a",
        tenant_id="tenant-a",
        request_id="request-a",
        permissions=frozenset({"report.read"}),
        authentication=AuthenticationContext(
            source=SecurityContextSource.BACKGROUND_TASK
        ),
    )
    child = parent.derive(
        delegated_permissions=frozenset({"report.read", "admin.all"}),
        agent_id="restricted_agent",
    )
    assert child.permissions == frozenset({"report.read"})
    assert "admin.all" not in child.permissions
