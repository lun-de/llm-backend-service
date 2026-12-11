"""基于 Redis 原子计数器的固定窗口限流。"""

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    allowed: bool
    remaining: int
    retry_after: int


class RedisRateLimiter:
    """跨进程共享限流状态；Redis 异常时可配置 fail-open。"""

    _SCRIPT = """
    local current = redis.call('INCR', KEYS[1])
    if current == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
    local ttl = redis.call('TTL', KEYS[1])
    return {current, ttl}
    """

    def __init__(self, redis: Any, *, limit: int, window_seconds: int, fail_open: bool) -> None:
        self.redis = redis
        self.limit = limit
        self.window_seconds = window_seconds
        self.fail_open = fail_open

    async def check(self, identity: str) -> RateLimitDecision:
        key = f"llm-backend:rate-limit:{identity}"
        try:
            current, ttl = await self.redis.eval(
                self._SCRIPT, 1, key, self.window_seconds
            )
        except Exception:
            logger.exception("rate_limiter_unavailable")
            if self.fail_open:
                return RateLimitDecision(True, self.limit, 0)
            return RateLimitDecision(False, 0, self.window_seconds)
        current_int = int(current)
        retry_after = max(int(ttl), 1)
        return RateLimitDecision(
            allowed=current_int <= self.limit,
            remaining=max(self.limit - current_int, 0),
            retry_after=retry_after,
        )
