"""Token 记账编排：持久化与价格计算均通过接口注入。"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from app.llm.types import TokenUsage


@dataclass(frozen=True, slots=True)
class TokenRecord:
    """一次模型调用的标准化 Token 与耗时记录。"""

    request_id: str
    user_id: str
    conversation_id: str | None
    model: str
    usage: TokenUsage
    latency_ms: int
    estimated_cost: Decimal | None = None


class TokenRecordSink(Protocol):
    """Token 记录持久化接口，当前由 LLMLogRepository 实现。"""

    async def save(self, record: TokenRecord) -> None: ...


class CostCalculator(Protocol):
    """可插拔价格策略；不同模型不能共用硬编码单价。"""

    def calculate(self, model: str, usage: TokenUsage) -> Decimal | None: ...


class TokenManager:
    """以 Provider Usage 为唯一事实来源，再委托 Sink 完成持久化。"""

    def __init__(
        self,
        *,
        sink: TokenRecordSink,
        cost_calculator: CostCalculator | None = None,
    ) -> None:
        self.sink = sink
        self.cost_calculator = cost_calculator

    async def record(
        self,
        *,
        request_id: str,
        user_id: str,
        conversation_id: str | None,
        model: str,
        usage: TokenUsage,
        latency_ms: int,
    ) -> TokenRecord:
        cost = self.cost_calculator.calculate(model, usage) if self.cost_calculator else None
        record = TokenRecord(
            request_id=request_id,
            user_id=user_id,
            conversation_id=conversation_id,
            model=model,
            usage=usage,
            latency_ms=latency_ms,
            estimated_cost=cost,
        )
        await self.sink.save(record)
        return record
