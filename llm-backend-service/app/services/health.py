"""基础设施就绪检查：验证 PostgreSQL 和 Redis 是否真的可用。"""

import asyncio
from typing import Any

from sqlalchemy import text

from app.core.config import get_settings
from app.db.redis import redis_client
from app.db.session import engine


async def _check_database() -> None:
    """执行最小 SQL，验证连接、认证和查询链路。"""

    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def _check_redis() -> None:
    """通过 PING 验证 Redis 链路。"""

    if not await redis_client.ping():
        raise RuntimeError("Redis ping returned false")


async def readiness() -> tuple[bool, dict[str, Any]]:
    """并行探测依赖并设置总超时，避免健康检查自身长时间挂起。"""

    timeout = max(
        get_settings().db_connect_timeout_seconds,
        get_settings().redis_connect_timeout_seconds,
    ) + 1
    results = await asyncio.gather(
        asyncio.wait_for(_check_database(), timeout=timeout),
        asyncio.wait_for(_check_redis(), timeout=timeout),
        return_exceptions=True,
    )
    names = ("database", "redis")
    checks = {
        name: {"status": "ok" if not isinstance(result, BaseException) else "error"}
        for name, result in zip(names, results, strict=True)
    }
    healthy = all(item["status"] == "ok" for item in checks.values())
    return healthy, checks
