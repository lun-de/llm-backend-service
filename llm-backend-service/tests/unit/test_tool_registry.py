import pytest
from pydantic import BaseModel, ConfigDict

from app.tools.exceptions import (
    ToolAlreadyRegisteredError,
    ToolDefinitionError,
    ToolNotFoundError,
)
from app.tools.registry import ToolRegistry
from app.tools.schema import ToolSchemaBuilder
from app.tools.types import (
    BaseTool,
    ToolContext,
    ToolDefinition,
    ToolPermissionContext,
)


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: int


async def handler(arguments, context):
    return {"value": arguments.value}


def definition(name: str = "lookup") -> ToolDefinition:
    return ToolDefinition(
        name=name,
        description="查询数据",
        arguments_model=Arguments,
        handler=handler,
    )


def test_registry_registers_lists_schemas_and_unregisters() -> None:
    registry = ToolRegistry()
    registry.register(definition())

    schema = registry.schemas({"lookup"})[0]
    assert registry.get("lookup").description == "查询数据"
    assert schema["strict"] is True
    assert schema["parameters"]["additionalProperties"] is False
    assert registry.schemas({"other"}) == ()
    assert registry.unregister("lookup").name == "lookup"

    with pytest.raises(ToolNotFoundError):
        registry.get("lookup")


def test_registry_rejects_duplicate_and_invalid_names() -> None:
    registry = ToolRegistry()
    registry.register(definition())
    with pytest.raises(ToolAlreadyRegisteredError):
        registry.register(definition())
    with pytest.raises(ValueError):
        registry.register(definition("invalid name"))


class NestedArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str


class ComplexArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: int
    nested: NestedArguments


class UnsafeArguments(BaseModel):
    """Pydantic 默认忽略额外字段，不允许作为工具参数契约。"""

    value: int


class RolePolicy:
    def __init__(self, role: str) -> None:
        self.role = role

    def is_allowed(self, context: ToolPermissionContext) -> bool:
        return self.role in context.roles


class BrokenPolicy:
    def is_allowed(self, context: ToolPermissionContext) -> bool:
        raise RuntimeError("permission backend unavailable")


class ClassBasedTool(BaseTool):
    name = "class_lookup"
    description = "类形式的查询工具"
    arguments_model = Arguments
    tags = frozenset({"query", "test.tool"})

    async def execute(self, arguments: BaseModel, context: ToolContext):
        return {"value": arguments.value, "user_id": context.user_id}


def test_schema_builder_closes_nested_models_without_exposing_python_objects() -> None:
    policy = RolePolicy("analyst")
    tool = ToolDefinition(
        name="complex_lookup",
        description="  查询复杂数据  ",
        arguments_model=ComplexArguments,
        handler=handler,
        permission_policy=policy,
        tags=frozenset({"query"}),
    )

    schema = ToolSchemaBuilder().build(tool)

    assert schema["description"] == "查询复杂数据"
    assert schema["parameters"]["additionalProperties"] is False
    assert schema["parameters"]["$defs"]["NestedArguments"][
        "additionalProperties"
    ] is False
    assert set(schema) == {"type", "name", "description", "parameters", "strict"}
    serialized = str(schema)
    assert "handler" not in serialized
    assert "permission_policy" not in serialized
    assert "RolePolicy" not in serialized


def test_registry_filters_static_dynamic_disabled_and_broken_permissions() -> None:
    registry = ToolRegistry()
    registry.register(definition("public"))
    registry.register(
        ToolDefinition(
            name="private",
            description="私有工具",
            arguments_model=Arguments,
            handler=handler,
            allowed_user_ids=frozenset({"user-a"}),
        )
    )
    registry.register(
        ToolDefinition(
            name="analyst_only",
            description="分析师工具",
            arguments_model=Arguments,
            handler=handler,
            permission_policy=RolePolicy("analyst"),
        )
    )
    registry.register(
        ToolDefinition(
            name="disabled_tool",
            description="禁用工具",
            arguments_model=Arguments,
            handler=handler,
            enabled=False,
        )
    )
    registry.register(
        ToolDefinition(
            name="broken_policy",
            description="策略异常工具",
            arguments_model=Arguments,
            handler=handler,
            permission_policy=BrokenPolicy(),
        )
    )

    user_a = ToolPermissionContext(
        user_id="user-a", roles=frozenset({"analyst"})
    )
    user_b = ToolPermissionContext(user_id="user-b")

    assert [tool.name for tool in registry.list_tools(user_a)] == [
        "public",
        "private",
        "analyst_only",
    ]
    assert [tool.name for tool in registry.list_tools(user_b)] == ["public"]
    # 管理视角仍可看到全部注册项，但模型 Schema 只包含权限通过的工具。
    assert len(registry.list()) == 5
    assert {item["name"] for item in registry.get_schemas(user_a)} == {
        "public",
        "private",
        "analyst_only",
    }
    assert registry.get_schemas(None, {"private", "analyst_only"}) == ()


def test_registry_accepts_base_tool_and_preserves_backend_handler() -> None:
    registry = ToolRegistry()
    instance = ClassBasedTool()

    registered = registry.register(instance)

    assert registered.name == "class_lookup"
    assert registered.handler.__self__ is instance
    assert instance.parameters_schema["additionalProperties"] is False
    assert registry.get_schemas(
        ToolPermissionContext(user_id="user-a"), {"class_lookup"}
    )[0]["name"] == "class_lookup"


def test_registry_validates_complete_tool_definition_at_registration() -> None:
    registry = ToolRegistry()
    invalid_definitions = (
        ToolDefinition("blank_description", " ", Arguments, handler),
        ToolDefinition("unsafe_arguments", "查询", UnsafeArguments, handler),
        ToolDefinition("bad_handler", "查询", Arguments, None),  # type: ignore[arg-type]
        ToolDefinition("bad_version", "查询", Arguments, handler, version="bad version"),
        ToolDefinition(
            "bad_tag",
            "查询",
            Arguments,
            handler,
            tags=frozenset({"Uppercase"}),
        ),
        ToolDefinition(
            "bad_timeout",
            "查询",
            Arguments,
            handler,
            timeout_seconds=0,
        ),
        ToolDefinition(
            "bad_result_limit",
            "查询",
            Arguments,
            handler,
            max_result_bytes=0,
        ),
        ToolDefinition(
            "bad_sensitive_field",
            "查询",
            Arguments,
            handler,
            sensitive_fields=frozenset({" "}),
        ),
        ToolDefinition(
            "bad_side_effect",
            "查询",
            Arguments,
            handler,
            side_effect="write",  # type: ignore[arg-type]
        ),
    )

    for tool in invalid_definitions:
        with pytest.raises(ToolDefinitionError):
            registry.register(tool)

    assert registry.list() == ()
