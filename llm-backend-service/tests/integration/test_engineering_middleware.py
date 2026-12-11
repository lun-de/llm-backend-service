import asyncio

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.middleware import RequestContextMiddleware
from app.core.monitoring import MetricsRegistry
from app.core.rate_limit import RateLimitDecision


class DenyLimiter:
    async def check(self, identity: str) -> RateLimitDecision:
        return RateLimitDecision(False, 0, 9)


def make_app(**setting_values) -> FastAPI:
    settings = Settings(app_env="test", _env_file=None, **setting_values)
    app = FastAPI()
    metrics = MetricsRegistry()
    app.state.metrics = metrics
    app.add_middleware(
        RequestContextMiddleware,
        settings=settings,
        metrics=metrics,
    )

    @app.get("/slow")
    async def slow():
        await asyncio.sleep(0.05)
        return {"ok": True}

    return app


async def test_request_timeout_returns_stable_error_and_trace_id() -> None:
    app = make_app(request_timeout_seconds=0.01)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/slow", headers={"X-Request-ID": "timeout-id"})
    assert response.status_code == 504
    assert response.headers["X-Request-ID"] == "timeout-id"
    assert response.json()["error"]["code"] == "REQUEST_TIMEOUT"


async def test_concurrency_limit_rejects_waiting_request() -> None:
    app = make_app(
        request_timeout_seconds=1,
        request_max_concurrency=1,
        request_concurrency_wait_seconds=0.01,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = asyncio.create_task(client.get("/slow"))
        await asyncio.sleep(0.005)
        second = await client.get("/slow")
        first_response = await first
    assert first_response.status_code == 200
    assert second.status_code == 503
    assert second.json()["error"]["code"] == "SERVER_BUSY"


async def test_metrics_use_route_template_not_concrete_path() -> None:
    app = make_app(request_timeout_seconds=1)

    @app.get("/items/{item_id}")
    async def item(item_id: str):
        return {"id": item_id}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/items/123")
    rendered = app.state.metrics.render()
    assert response.status_code == 200
    assert 'route="/items/{item_id}"' in rendered
    assert "llm_backend_http_request_duration_seconds_bucket" in rendered


async def test_rate_limit_returns_429_and_retry_after() -> None:
    settings = Settings(app_env="development", rate_limit_enabled=True, _env_file=None)
    app = FastAPI()
    app.add_middleware(
        RequestContextMiddleware,
        settings=settings,
        rate_limiter=DenyLimiter(),
        metrics=MetricsRegistry(),
    )

    @app.get("/limited")
    async def limited():
        return {"ok": True}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/limited", headers={"X-User-ID": "user-a"})
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "9"
    assert response.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
