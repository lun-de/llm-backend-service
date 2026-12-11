"""向后兼容的用户身份依赖；真实入口统一使用 Security Context。"""

from typing import Annotated

from fastapi import Request

from app.security.dependencies import get_security_context


async def get_current_user_id(
    request: Request,
) -> str:
    """兼容旧 Controller；user_id 来自已验证 Security Context。"""

    return (await get_security_context(request)).user_id
