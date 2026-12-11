"""Phase 14.3 Security Context 与身份边界测试。"""

import base64
import hashlib
import hmac
import json
import time

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.exceptions import register_exception_handlers
from app.core.security import get_current_user_id
from app.security.dependencies import get_security_context
from app.security.context import AuthenticationContext, SecurityContext, SecurityContextSource


def _jwt(payload: dict, secret: str) -> str:
    def encode(value: dict) -> str:
        raw = json.dumps(value, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    header = encode({"alg": "HS256", "typ": "JWT"})
    body = encode(payload)
    signature = hmac.new(secret.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest()
    return f"{header}.{body}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode()}"


def test_child_context_cannot_elevate_permissions() -> None:
    parent = SecurityContext(
        user_id="u1",
        tenant_id="t1",
        request_id="r1",
        permissions=frozenset({"tool.read", "rag.read"}),
        authentication=AuthenticationContext(source=SecurityContextSource.DEVELOPMENT),
    )
    child = parent.derive(
        delegated_permissions=frozenset({"tool.read", "admin.all"}), agent_id="worker"
    )
    assert child.permissions == frozenset({"tool.read"})
    assert child.tenant_id == parent.tenant_id


@pytest.mark.asyncio
async def test_production_rejects_unsigned_identity_headers() -> None:
    app = FastAPI()
    app.state.settings = Settings(
        app_env="production", workflow_enabled=False, _env_file=None
    )
    register_exception_handlers(app)

    @app.get("/")
    async def endpoint(request: Request):
        return {"user_id": await get_current_user_id(request)}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/", headers={"X-User-ID": "attacker"})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_production_accepts_valid_signed_bearer() -> None:
    secret = "a-production-test-secret"
    app = FastAPI()
    app.state.settings = Settings(
        app_env="production",
        security_jwt_hs256_secret=secret,
        security_jwt_issuer="issuer",
        security_jwt_audience="service",
        workflow_enabled=False,
        _env_file=None,
    )
    register_exception_handlers(app)

    @app.get("/")
    async def endpoint(request: Request):
        context = await get_security_context(request)
        return {"user_id": context.user_id, "tenant_id": context.tenant_id}

    token = _jwt(
        {
            "sub": "user-1",
            "tid": "tenant-1",
            "iss": "issuer",
            "aud": "service",
            "exp": int(time.time()) + 60,
        },
        secret,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json() == {"user_id": "user-1", "tenant_id": "tenant-1"}
