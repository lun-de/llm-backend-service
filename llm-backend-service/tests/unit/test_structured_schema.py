import pytest
from pydantic import ValidationError

from app.schemas.structured import OrderAnalysis, RiskLevel


def test_order_analysis_generates_strict_json_schema() -> None:
    response_format = OrderAnalysis.response_format()
    schema = response_format["schema"]

    assert response_format["type"] == "json_schema"
    assert response_format["name"] == "order_analysis"
    assert response_format["strict"] is True
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {
        "order_count",
        "total_amount",
        "risk_level",
        "analysis",
    }
    assert schema["$defs"]["RiskLevel"]["enum"] == ["low", "medium", "high"]


def test_order_analysis_validates_types_enum_and_extra_fields() -> None:
    output = OrderAnalysis.model_validate_json(
        '{"order_count":12,"total_amount":99.5,'
        '"risk_level":"low","analysis":"风险较低"}',
        strict=True,
    )
    assert output.risk_level is RiskLevel.LOW

    with pytest.raises(ValidationError):
        OrderAnalysis.model_validate_json(
            '{"order_count":"12","total_amount":99.5,'
            '"risk_level":"low","analysis":"风险较低"}',
            strict=True,
        )
    with pytest.raises(ValidationError):
        OrderAnalysis.model_validate_json(
            '{"order_count":12,"total_amount":99.5,'
            '"risk_level":"critical","analysis":"风险较低"}',
            strict=True,
        )
    with pytest.raises(ValidationError):
        OrderAnalysis.model_validate_json(
            '{"order_count":12,"total_amount":99.5,'
            '"risk_level":"low","analysis":"风险较低","extra":true}',
            strict=True,
        )
