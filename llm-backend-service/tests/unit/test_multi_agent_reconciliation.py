"""企业对账确定性金额与数据质量规则测试。"""

from app.multi_agent.reconciliation import DeterministicReconciliationService


def test_reconciliation_matches_amounts_and_reports_differences() -> None:
    result = DeterministicReconciliationService().reconcile(
        {
            "records": [
                {"record_id": "ok", "amount": "10.001", "system": "ledger"},
                {"record_id": "ok", "amount": "10.00", "system": "payment"},
                {"record_id": "diff", "amount": "9.00", "system": "ledger"},
                {"record_id": "diff", "amount": "8.00", "system": "payment"},
                {"record_id": "missing", "amount": "1", "system": "ledger"},
            ]
        }
    )
    assert result["calculation_source"] == "deterministic_python"
    assert result["matched_count"] == 1
    assert result["difference_count"] == 2
    assert [item["reason"] for item in result["differences"]] == [
        "amount_mismatch",
        "missing_counterpart",
    ]


def test_data_quality_reports_invalid_and_duplicate_records() -> None:
    result = DeterministicReconciliationService().analyze_quality(
        {
            "records": [
                {"record_id": "1", "amount": "bad", "system": "a"},
                {"record_id": "1", "amount": 1, "system": "a"},
                {"record_id": "", "amount": 1, "system": "b"},
            ]
        }
    )
    assert result["invalid_count"] == 2
    assert result["duplicate_count"] == 1

