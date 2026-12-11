"""订单与对账工具：只负责参数适配，业务数据统一来自 Service。"""

from datetime import date as Date

from pydantic import BaseModel, ConfigDict, Field

from app.repositories.mock_order_repository import DeterministicMockOrderRepository
from app.services.order_analysis_service import OrderAnalysisService
from app.tools.types import ToolContext, ToolDefinition


class DateArguments(BaseModel):
    """三个业务查询工具共用的严格日期参数。"""

    model_config = ConfigDict(extra="forbid")

    date: Date = Field(description="查询日期，格式 YYYY-MM-DD")


def order_tool_definitions(
    service: OrderAnalysisService | None = None,
) -> tuple[ToolDefinition, ...]:
    """创建三个业务工具；默认数据源被明确标记为 Mock Repository。"""

    order_service = service or OrderAnalysisService(
        DeterministicMockOrderRepository()
    )

    async def query_order_count(
        arguments: DateArguments, context: ToolContext
    ) -> dict:
        return await order_service.query_order_count(arguments.date)

    async def query_order_amount(
        arguments: DateArguments, context: ToolContext
    ) -> dict:
        return await order_service.query_order_amount(arguments.date)

    async def query_reconciliation_status(
        arguments: DateArguments, context: ToolContext
    ) -> dict:
        return await order_service.query_reconciliation_status(arguments.date)

    return (
        ToolDefinition(
            name="query_order_count",
            description=(
                "查询指定日期的订单数量。当前部署使用明确标记的确定性 Mock 数据源，"
                "结果不代表生产订单数据。"
            ),
            arguments_model=DateArguments,
            handler=query_order_count,
            concurrency_safe=True,
            tags=frozenset({"order", "mock-data", "read-only"}),
        ),
        ToolDefinition(
            name="query_order_amount",
            description=(
                "查询指定日期的订单总金额。当前部署使用明确标记的确定性 Mock 数据源，"
                "结果不代表生产订单数据。"
            ),
            arguments_model=DateArguments,
            handler=query_order_amount,
            concurrency_safe=True,
            tags=frozenset({"order", "mock-data", "read-only"}),
        ),
        ToolDefinition(
            name="query_reconciliation_status",
            description=(
                "查询指定日期的对账状态和异常数量。当前部署使用明确标记的确定性 Mock "
                "数据源，结果不代表生产对账数据。"
            ),
            arguments_model=DateArguments,
            handler=query_reconciliation_status,
            concurrency_safe=True,
            tags=frozenset({"reconciliation", "mock-data", "read-only"}),
        ),
    )
