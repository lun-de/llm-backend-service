"""可替换的数据源边界；Mock 只作为显式综合验收数据源。"""

from typing import Any, Protocol


class ReconciliationSource(Protocol):
    name: str

    async def collect(self, parameters: dict[str, Any]) -> list[dict[str, Any]]: ...


class MockReconciliationSource:
    """明确标记 data_source=mock，不能冒充真实企业数据源。"""

    name = "mock"

    def __init__(self, records: list[dict[str, Any]]) -> None:
        self.records = records

    async def collect(self, parameters: dict[str, Any]) -> list[dict[str, Any]]:
        supplied = parameters.get("records")
        records = supplied if isinstance(supplied, list) else self.records
        if any(not isinstance(item, dict) for item in records):
            raise ValueError("Mock reconciliation records must be objects")
        return [dict(item, data_source="mock") for item in records]
