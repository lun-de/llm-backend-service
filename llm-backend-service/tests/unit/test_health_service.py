import pytest

from app.services import health


@pytest.mark.asyncio
async def test_readiness_reports_both_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    async def ok() -> None:
        return None

    monkeypatch.setattr(health, "_check_database", ok)
    monkeypatch.setattr(health, "_check_redis", ok)
    healthy, checks = await health.readiness()
    assert healthy is True
    assert checks == {"database": {"status": "ok"}, "redis": {"status": "ok"}}


@pytest.mark.asyncio
async def test_readiness_hides_dependency_error_details(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail() -> None:
        raise RuntimeError("secret connection detail")

    async def ok() -> None:
        return None

    monkeypatch.setattr(health, "_check_database", fail)
    monkeypatch.setattr(health, "_check_redis", ok)
    healthy, checks = await health.readiness()
    assert healthy is False
    assert checks["database"] == {"status": "error"}
    assert "secret" not in str(checks)

