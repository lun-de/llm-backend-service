from app.core.rate_limit import RedisRateLimiter


class RedisStub:
    def __init__(self, values=None, error: Exception | None = None) -> None:
        self.values = values
        self.error = error

    async def eval(self, *args):
        if self.error:
            raise self.error
        return self.values


async def test_redis_rate_limiter_allows_until_limit() -> None:
    limiter = RedisRateLimiter(
        RedisStub([2, 37]), limit=3, window_seconds=60, fail_open=True
    )
    decision = await limiter.check("user:a")
    assert decision.allowed is True
    assert decision.remaining == 1
    assert decision.retry_after == 37


async def test_redis_rate_limiter_rejects_over_limit() -> None:
    limiter = RedisRateLimiter(
        RedisStub([4, 20]), limit=3, window_seconds=60, fail_open=True
    )
    decision = await limiter.check("user:a")
    assert decision.allowed is False
    assert decision.remaining == 0
    assert decision.retry_after == 20


async def test_redis_rate_limiter_can_fail_open_or_closed() -> None:
    open_limiter = RedisRateLimiter(
        RedisStub(error=ConnectionError()), limit=3, window_seconds=60, fail_open=True
    )
    closed_limiter = RedisRateLimiter(
        RedisStub(error=ConnectionError()), limit=3, window_seconds=60, fail_open=False
    )
    assert (await open_limiter.check("user:a")).allowed is True
    assert (await closed_limiter.check("user:a")).allowed is False
