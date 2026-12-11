"""进程级异步 Redis 客户端及关闭逻辑。"""

from redis.asyncio import Redis

from app.core.config import get_settings

settings = get_settings()
redis_client: Redis = Redis.from_url(
    settings.redis_url,
    encoding="utf-8",
    decode_responses=True,
    socket_connect_timeout=settings.redis_connect_timeout_seconds,
)


async def close_redis() -> None:
    """应用退出时关闭 Redis 连接。"""

    await redis_client.aclose()
