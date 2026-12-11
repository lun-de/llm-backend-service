"""安全指标不能包含用户、Tenant 或资源等高基数标签。"""

from app.core.monitoring import MetricsRegistry


def test_security_decision_metric_uses_only_bounded_labels():
    metrics = MetricsRegistry()
    metrics.security_decision(
        decision="deny", risk_level="high", reason="PERMISSION_MISSING"
    )
    rendered = metrics.render()
    assert "llm_backend_security_decisions_total" in rendered
    assert 'decision="deny"' in rendered
    assert 'reason="PERMISSION_MISSING"' in rendered
    assert "tenant-a" not in rendered
    assert "user-a" not in rendered
