from httpx import ASGITransport, AsyncClient

from app.main import app


async def test_liveness_has_uniform_envelope_and_request_id() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/v1/health/live", headers={"X-Request-ID": "test-request-id"}
        )
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "test-request-id"
    assert response.json() == {
        "request_id": "test-request-id",
        "data": {"status": "ok"},
        "meta": {},
    }


async def test_openapi_is_available() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/openapi.json")
    assert response.status_code == 200
    assert "/api/v1/health/ready" in response.json()["paths"]


async def test_prometheus_metrics_endpoint_is_available() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await client.get("/api/v1/health/live")
        response = await client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "llm_backend_http_requests_total" in response.text
    assert 'route="/api/v1/health/live"' in response.text
