"""明确标记的确定性订单 Mock Repository。

项目当前没有真实订单业务表。本 Repository 只用于本地 Agent 演示和自动化测试，
返回值始终由日期确定，并通过 ``is_mock``/``source_name`` 阻止调用方把它误认为
生产订单数据。接入真实订单库时应实现同一个 ``OrderRepository`` 协议并替换注入。
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True, slots=True)
class DailyOrderSnapshot:
    date: date
    order_count: int
    total_amount: Decimal
    currency: str
    reconciliation_status: str
    exception_count: int
    source_name: str
    is_mock: bool


class OrderRepository(Protocol):
    async def get_daily_snapshot(self, query_date: date) -> DailyOrderSnapshot: ...


class DeterministicMockOrderRepository:
    """不访问数据库、结果可控可重复的非生产数据源。"""

    source_name = "deterministic_mock_order_repository"
    is_mock = True

    async def get_daily_snapshot(self, query_date: date) -> DailyOrderSnapshot:
        ordinal = query_date.toordinal()
        order_count = 1_000 + ordinal % 9_000
        amount_cents = 1_000_000 + ordinal % 9_000_000
        statuses = ("completed", "processing", "failed")
        status = statuses[ordinal % len(statuses)]
        exception_count = 0 if status == "completed" else 1 + ordinal % 23
        return DailyOrderSnapshot(
            date=query_date,
            order_count=order_count,
            total_amount=Decimal(amount_cents) / Decimal(100),
            currency="CNY",
            reconciliation_status=status,
            exception_count=exception_count,
            source_name=self.source_name,
            is_mock=self.is_mock,
        )
