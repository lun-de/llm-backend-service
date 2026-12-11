"""将后端工具定义转换为 Provider Function Calling Schema。"""

import copy
import re
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from app.tools.exceptions import ToolDefinitionError
from app.tools.types import ToolSideEffect

if TYPE_CHECKING:
    from app.tools.types import ToolDefinition


TOOL_NAME_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")
TOOL_TAG_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
TOOL_VERSION_PATTERN = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,31}$")


class ToolSchemaBuilder:
    """校验 ToolDefinition 并生成严格、无内部对象的模型 Schema。"""

    def validate(self, tool: "ToolDefinition") -> None:
        if not isinstance(tool.name, str) or not TOOL_NAME_PATTERN.fullmatch(tool.name):
            raise ToolDefinitionError(f"Invalid tool name: {tool.name}")
        if not isinstance(tool.description, str) or not tool.description.strip():
            raise ToolDefinitionError("Tool description cannot be blank")
        if len(tool.description.strip()) > 1_024:
            raise ToolDefinitionError("Tool description is too long")
        if not isinstance(tool.arguments_model, type) or not issubclass(
            tool.arguments_model, BaseModel
        ):
            raise ToolDefinitionError("arguments_model must be a Pydantic BaseModel class")
        if tool.arguments_model.model_config.get("extra") != "forbid":
            raise ToolDefinitionError(
                "arguments_model must configure extra='forbid'"
            )
        if not callable(tool.handler):
            raise ToolDefinitionError("Tool handler must be callable")
        if not isinstance(tool.enabled, bool):
            raise ToolDefinitionError("enabled must be a boolean")
        if not isinstance(tool.version, str) or not TOOL_VERSION_PATTERN.fullmatch(
            tool.version
        ):
            raise ToolDefinitionError("Tool version is invalid")
        if tool.allowed_user_ids is not None:
            if not isinstance(tool.allowed_user_ids, frozenset):
                raise ToolDefinitionError("allowed_user_ids must be a frozenset")
            if any(
                not isinstance(user_id, str) or not user_id.strip()
                for user_id in tool.allowed_user_ids
            ):
                raise ToolDefinitionError("allowed_user_ids cannot contain blank values")
        if not isinstance(tool.tags, frozenset):
            raise ToolDefinitionError("Tool tags must be a frozenset")
        if any(not TOOL_TAG_PATTERN.fullmatch(tag) for tag in tool.tags):
            raise ToolDefinitionError("Tool tags must use lowercase safe names")
        if not isinstance(tool.side_effect, ToolSideEffect):
            raise ToolDefinitionError("side_effect must be a ToolSideEffect")
        if not isinstance(tool.concurrency_safe, bool):
            raise ToolDefinitionError("concurrency_safe must be a boolean")
        if tool.timeout_seconds is not None and (
            isinstance(tool.timeout_seconds, bool) or tool.timeout_seconds <= 0
        ):
            raise ToolDefinitionError("timeout_seconds must be greater than zero")
        if tool.max_result_bytes is not None and (
            isinstance(tool.max_result_bytes, bool) or tool.max_result_bytes <= 0
        ):
            raise ToolDefinitionError("max_result_bytes must be greater than zero")
        if not isinstance(tool.sensitive_fields, frozenset):
            raise ToolDefinitionError("sensitive_fields must be a frozenset")
        if any(
            not isinstance(field, str) or not field.strip()
            for field in tool.sensitive_fields
        ):
            raise ToolDefinitionError("sensitive_fields cannot contain blank values")
        if not isinstance(tool.required_permissions, frozenset) or any(
            not value.strip() for value in tool.required_permissions
        ):
            raise ToolDefinitionError("required_permissions must contain safe non-blank values")
        if tool.risk_level not in {"low", "medium", "high", "critical"}:
            raise ToolDefinitionError("risk_level is invalid")
        if not isinstance(tool.requires_approval, bool):
            raise ToolDefinitionError("requires_approval must be a boolean")
        if tool.execution_profile not in {"in_process_restricted", "isolated_worker", "container"}:
            raise ToolDefinitionError("execution_profile is invalid")
        if tool.permission_policy is not None and not callable(
            getattr(tool.permission_policy, "is_allowed", None)
        ):
            raise ToolDefinitionError(
                "permission_policy must implement is_allowed(context)"
            )

        # 提前生成一次 Schema，让不受支持的 Pydantic 类型在注册期失败，而不是
        # 第一次线上模型调用时才暴露问题。
        try:
            schema = tool.arguments_model.model_json_schema()
        except Exception as exc:
            raise ToolDefinitionError("Cannot generate tool parameter schema") from exc
        if schema.get("type") != "object":
            raise ToolDefinitionError("Tool parameter schema root must be an object")

    def parameters_schema(self, tool: "ToolDefinition") -> dict[str, Any]:
        """返回深拷贝后的严格参数 Schema，不修改 Pydantic 的缓存对象。"""

        self.validate(tool)
        schema = copy.deepcopy(tool.arguments_model.model_json_schema())
        self._close_object_schemas(schema)
        schema["additionalProperties"] = False
        return schema

    def build(self, tool: "ToolDefinition") -> dict[str, Any]:
        """仅导出模型需要的字段，不泄漏 handler 或权限策略对象。"""

        return {
            "type": "function",
            "name": tool.name,
            "description": tool.description.strip(),
            "parameters": self.parameters_schema(tool),
            "strict": True,
        }

    @classmethod
    def _close_object_schemas(cls, node: Any) -> None:
        """递归关闭 Pydantic 嵌套模型的额外字段。"""

        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
            for value in node.values():
                cls._close_object_schemas(value)
        elif isinstance(node, list):
            for value in node:
                cls._close_object_schemas(value)
