from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.exceptions import AppError, register_exception_handlers
from app.core.middleware import RequestContextMiddleware


def make_error_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    @app.get("/domain-error")
    async def domain_error() -> None:
        raise AppError("TEST_ERROR", "safe message", status_code=409)

    @app.get("/unexpected-error")
    async def unexpected_error() -> None:
        raise RuntimeError("sensitive internal detail")

    return app


async def test_domain_error_uses_public_contract() -> None:
    transport = ASGITransport(app=make_error_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/domain-error", headers={"X-Request-ID": "error-id"})
    assert response.status_code == 409
    assert response.json()["error"] == {
        "code": "TEST_ERROR",
        "message": "safe message",
        "details": {},
    }


async def test_unexpected_error_is_not_exposed() -> None:
    transport = ASGITransport(app=make_error_app(), raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/unexpected-error", headers={"X-Request-ID": "error-id"})
    assert response.status_code == 500
    assert response.json() == {
        "request_id": "error-id",
        "error": {
            "code": "INTERNAL_ERROR",
            "message": "An unexpected error occurred",
            "details": {},
        },
    }
    assert "sensitive internal detail" not in response.text

