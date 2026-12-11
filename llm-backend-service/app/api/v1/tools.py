"""工具目录只读接口：公开当前用户可用工具，不接受远程函数注册。"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.response import success
from app.core.security import get_current_user_id
from app.tools.factory import get_tool_registry
from app.tools.registry import ToolRegistry
from app.tools.types import ToolPermissionContext

router = APIRouter(prefix="/tools", tags=["tools"])


@router.get("")
async def list_tools(
    request: Request,
    user_id: Annotated[str, Depends(get_current_user_id)],
    registry: Annotated[ToolRegistry, Depends(get_tool_registry)],
) -> dict:
    """列出配置白名单和用户权限共同允许的受控工具 Schema。"""

    allowed_names = set(request.app.state.settings.tool_allowed_names)
    items = list(
        registry.get_schemas(
            ToolPermissionContext(user_id=user_id),
            allowed_names,
        )
    )
    return success({"items": items})
