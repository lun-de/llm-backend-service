from decimal import Decimal

import pytest

from app.llm.token_manager import TokenManager
from app.llm.types import TokenUsage


class Sink:
    def __init__(self) -> None:
        self.records = []

    async def save(self, record) -> None:
        self.records.append(record)


class Calculator:
    def calculate(self, model: str, usage: TokenUsage) -> Decimal | None:
        assert model == "priced-model"
        return Decimal(usage.total_tokens) / Decimal(1000)


@pytest.mark.asyncio
async def test_token_manager_uses_provider_usage_and_pluggable_cost() -> None:
    sink = Sink()
    manager = TokenManager(sink=sink, cost_calculator=Calculator())
    usage = TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15)
    record = await manager.record(
        request_id="req-1",
        user_id="user-1",
        conversation_id="conversation-1",
        model="priced-model",
        usage=usage,
        latency_ms=42,
    )
    assert record.usage is usage
    assert record.estimated_cost == Decimal("0.015")
    assert sink.records == [record]
