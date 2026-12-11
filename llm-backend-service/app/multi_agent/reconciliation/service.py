"""企业对账 Multi-Agent 使用的确定性数据质量与金额匹配服务。"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any


class DeterministicReconciliationService:
    """金额归一化、记录匹配和差异统计全部由 Python 执行。"""

    @staticmethod
    def _amount(value: object) -> Decimal:
        try:
            return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"invalid reconciliation amount: {value!r}") from exc

    def reconcile(self, payload: dict[str, Any]) -> dict[str, Any]:
        records = payload.get("records") or []
        if not isinstance(records, list):
            raise ValueError("records must be a list")
        grouped: dict[str, list[dict[str, Any]]] = {}
        for index, raw in enumerate(records):
            if not isinstance(raw, dict) or not str(raw.get("record_id", "")).strip():
                raise ValueError(f"record at index {index} requires record_id")
            normalized = {
                **raw,
                "record_id": str(raw["record_id"]),
                "amount": str(self._amount(raw.get("amount", 0))),
                "system": str(raw.get("system", "unknown")),
            }
            grouped.setdefault(normalized["record_id"], []).append(normalized)
        matched = 0
        differences: list[dict[str, Any]] = []
        for record_id in sorted(grouped):
            rows = grouped[record_id]
            amounts = {row["amount"] for row in rows}
            systems = {row["system"] for row in rows}
            if len(rows) >= 2 and len(amounts) == 1 and len(systems) >= 2:
                matched += 1
            else:
                differences.append(
                    {
                        "record_id": record_id,
                        "amounts": sorted(amounts),
                        "systems": sorted(systems),
                        "rows": rows,
                        "reason": (
                            "missing_counterpart"
                            if len(rows) < 2 or len(systems) < 2
                            else "amount_mismatch"
                        ),
                    }
                )
        return {
            "calculation_source": "deterministic_python",
            "record_count": len(records),
            "business_key_count": len(grouped),
            "matched_count": matched,
            "difference_count": len(differences),
            "differences": differences,
        }

    def analyze_quality(self, payload: dict[str, Any]) -> dict[str, Any]:
        records = payload.get("records") or []
        invalid: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        duplicate_count = 0
        for index, raw in enumerate(records):
            if not isinstance(raw, dict):
                invalid.append({"index": index, "reason": "not_an_object"})
                continue
            record_id = str(raw.get("record_id", "")).strip()
            system = str(raw.get("system", "unknown"))
            try:
                self._amount(raw.get("amount", 0))
            except ValueError:
                invalid.append({"index": index, "reason": "invalid_amount"})
            if not record_id:
                invalid.append({"index": index, "reason": "missing_record_id"})
            key = (record_id, system)
            if key in seen:
                duplicate_count += 1
            seen.add(key)
        return {
            "calculation_source": "deterministic_python",
            "record_count": len(records),
            "invalid_count": len(invalid),
            "duplicate_count": duplicate_count,
            "invalid_records": invalid,
        }

