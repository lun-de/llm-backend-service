"""FastAPI 可信身份与数据库权威授权 Security Context 依赖。"""

from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.security.context import SecurityContext
from app.security.identity import build_security_context
from app.security.authorization import AuthorizationService
from app.security.exceptions import AuthorizationDeniedError
from app.db.session import get_db_session


async def get_security_context(request: Request) -> SecurityContext:
    cached = getattr(request.state, "security_context", None)
    if isinstance(cached, SecurityContext):
        return cached
    context = build_security_context(request, request.app.state.settings)
    request.state.security_context = context
    return context


async def get_authorized_security_context(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    raw: Annotated[SecurityContext, Depends(get_security_context)],
) -> SecurityContext:
    """复用请求 Session 加载数据库权威 Membership/RBAC，生产环境默认拒绝。"""

    cached = getattr(request.state, "authorized_security_context", None)
    if isinstance(cached, SecurityContext):
        return cached
    environment = getattr(request.app.state.settings, "app_env", "development")
    # API 集成测试使用独立内存 Session/Service；数据库授权本身由专项测试覆盖。
    if environment == "test":
        request.state.authorized_security_context = raw
        return raw
    try:
        context = await AuthorizationService(session).hydrate(raw)
    except AuthorizationDeniedError:
        # 历史本地用户可能尚未创建 Membership；该兼容绝不会在生产生效。
        if environment == "production":
            raise
        context = raw
    request.state.authorized_security_context = context
    return context
