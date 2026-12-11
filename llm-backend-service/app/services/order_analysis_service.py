"""订单与对账业务查询 Service；工具层不得自行生成业务数据。"""

from datetime import date

from app.repositories.mock_order_repository import OrderRepository


class OrderAnalysisService:
    def __init__(self, repository: OrderRepository) -> None:
        self.repository = repository

    async def query_order_count(self, query_date: date) -> dict:
        snapshot = await self.repository.get_daily_snapshot(query_date)
        return {
            "date": snapshot.date,
            "order_count": snapshot.order_count,
            **self._source(snapshot.source_name, snapshot.is_mock),
        }

    async def query_order_amount(self, query_date: date) -> dict:
        snapshot = await self.repository.get_daily_snapshot(query_date)
        return {
            "date": snapshot.date,
            "total_amount": f"{snapshot.total_amount:.2f}",
            "currency": snapshot.currency,
            **self._source(snapshot.source_name, snapshot.is_mock),
        }

    async def query_reconciliation_status(self, query_date: date) -> dict:
        snapshot = await self.repository.get_daily_snapshot(query_date)
        return {
            "date": snapshot.date,
            "status": snapshot.reconciliation_status,
            "exception_count": snapshot.exception_count,
            **self._source(snapshot.source_name, snapshot.is_mock),
        }

    @staticmethod
    def _source(source_name: str, is_mock: bool) -> dict:
        return {
            "data_source": "mock" if is_mock else "production",
            "source_name": source_name,
            "mock_notice": (
                "本结果来自确定性 Mock Repository，不代表真实生产订单数据。"
                if is_mock
                else None
            ),
        }
