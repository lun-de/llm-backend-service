"""Tool Registry：工具注册、校验、权限筛选及 Schema 输出。"""

from app.tools.exceptions import ToolAlreadyRegisteredError, ToolNotFoundError
from app.tools.schema import ToolSchemaBuilder
from app.tools.types import BaseTool, ToolDefinition, ToolPermissionContext


class ToolRegistry:
    """进程级工具目录；相同名称只允许注册一次。"""

    def __init__(self, schema_builder: ToolSchemaBuilder | None = None) -> None:
        self._tools: dict[str, ToolDefinition] = {}
        self._schema_builder = schema_builder or ToolSchemaBuilder()

    def register(self, tool: ToolDefinition | BaseTool) -> ToolDefinition:
        """注册后端受控函数，拒绝非法或重复名称。"""

        definition = tool.to_definition() if isinstance(tool, BaseTool) else tool
        self._schema_builder.validate(definition)
        if definition.name in self._tools:
            raise ToolAlreadyRegisteredError(
                f"Tool already registered: {definition.name}"
            )
        self._tools[definition.name] = definition
        return definition

    def unregister(self, name: str) -> ToolDefinition:
        """注销工具并返回原定义。"""

        try:
            return self._tools.pop(name)
        except KeyError as exc:
            raise ToolNotFoundError(f"Tool not found: {name}") from exc

    def get(self, name: str) -> ToolDefinition:
        """按名称读取工具；不存在时返回标准化异常。"""

        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolNotFoundError(f"Tool not found: {name}") from exc

    def list(self) -> tuple[ToolDefinition, ...]:
        """后端管理视角：按注册顺序返回全部定义，包括 disabled 工具。"""

        return tuple(self._tools.values())

    def list_tools(
        self,
        user_context: ToolPermissionContext | None = None,
        allowed_names: set[str] | None = None,
    ) -> tuple[ToolDefinition, ...]:
        """模型视角：按服务端白名单与用户权限筛选可用工具。"""

        available: list[ToolDefinition] = []
        for tool in self._tools.values():
            if allowed_names is not None and tool.name not in allowed_names:
                continue
            try:
                permitted = tool.is_allowed(user_context)
            except Exception:
                # 权限策略异常必须 fail closed，不能意外向模型暴露工具。
                permitted = False
            if permitted:
                available.append(tool)
        return tuple(available)

    def get_schemas(
        self,
        user_context: ToolPermissionContext | None = None,
        allowed_names: set[str] | None = None,
    ) -> tuple[dict, ...]:
        """输出 Provider Function Schema，不包含 handler/Policy 等 Python 对象。"""

        return tuple(
            self._schema_builder.build(tool)
            for tool in self.list_tools(user_context, allowed_names)
        )

    def schemas(
        self,
        allowed_names: set[str] | None = None,
        permission_context: ToolPermissionContext | None = None,
    ) -> tuple[dict, ...]:
        """兼容 Phase 5 调用方式，并支持新增动态权限上下文。"""

        return self.get_schemas(permission_context, allowed_names)
