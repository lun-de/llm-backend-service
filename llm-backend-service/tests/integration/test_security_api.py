"""Security API 认证主体约束、授权审计与敏感扫描测试。"""

from types import SimpleNamespace

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.v1.security import router
from app.core.exceptions import register_exception_handlers
from app.db.session import get_db_session
from app.models.security import SecurityTenant
from app.security.context import (
    AuthenticationContext,
    ResourceScope,
    SecurityContext,
    SecurityContextSource,
)
from app.security.dependencies import get_security_context


async def test_security_me_authorize_and_scan(db_session):
    db_session.add(SecurityTenant(id="tenant-a", name="Tenant A", status="active"))
    await db_session.commit()
    context = SecurityContext(
        user_id="user-a",
        tenant_id="tenant-a",
        request_id="request-a",
        permissions=frozenset({"tool.read"}),
        resource_scope=ResourceScope(classifications=frozenset({"internal"})),
        authentication=AuthenticationContext(
            source=SecurityContextSource.BACKGROUND_TASK
        ),
    )

    async def session_override():
        yield db_session

    async def security_override():
        return context

    app = FastAPI()
    app.state.settings = SimpleNamespace(metrics_enabled=False)
    app.dependency_overrides[get_db_session] = session_override
    app.dependency_overrides[get_security_context] = security_override
    register_exception_handlers(app)
    app.include_router(router, prefix="/api/v1")

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        me = await client.get("/api/v1/security/me")
        allowed = await client.post(
            "/api/v1/security/authorize",
            json={
                "action": "read",
                "resource_type": "tool",
                "resource_id": "tool-a",
                "required_permission": "tool.read",
            },
        )
        denied = await client.post(
            "/api/v1/security/authorize",
            json={
                "action": "delete",
                "resource_type": "tool",
                "resource_id": "tool-a",
                "required_permission": "tool.delete",
            },
        )
        scan = await client.post(
            "/api/v1/security/scan",
            json={"text": "联系 test@example.com，api_key=very-secret-value"},
        )
        policies = await client.get("/api/v1/security/policies")

    assert me.status_code == 200
    assert me.json()["data"]["tenant_id"] == "tenant-a"
    assert allowed.json()["data"]["effect"] == "allow"
    # /authorize 返回决策而不是把 deny 伪装成 HTTP 故障，实际资源入口仍必须强制执行。
    assert denied.json()["data"]["effect"] == "deny"
    assert scan.json()["data"]["blocked"] is True
    assert "very-secret-value" not in scan.json()["data"]["masked_text"]
    assert policies.status_code == 403
    assert policies.json()["error"]["code"] == "SECURITY_PERMISSION_DENIED"
