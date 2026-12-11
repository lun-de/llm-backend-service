"""组装并缓存应用级 Tool Registry。"""

from functools import lru_cache

from app.tools.business import business_tool_definitions
from app.core.config import get_settings
from app.integrations.mcp.factory import build_error_collection_client
from app.tools.registry import ToolRegistry


@lru_cache
def get_tool_registry() -> ToolRegistry:
    """注册内建业务工具并返回只读约定的进程级 Registry。"""

    registry = ToolRegistry()
    settings = get_settings()
    for tool in business_tool_definitions(
        error_collection_client=build_error_collection_client(settings),
        settings=settings,
    ):
        registry.register(tool)
    return registry
