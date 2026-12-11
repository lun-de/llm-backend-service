"""Phase 10.12 企业数据分析 Agent V1.0 最终综合场景。"""

import json
from typing import Any
from uuid import uuid4

from app.agent import (
    AgentContext,
    AgentExecutor,
    AgentRuntime,
    AgentStatus,
    ExecutionController,
)
from app.llm.types import GenerationRequest, LLMResponse, TokenUsage, ToolCall
from app.tools.business import business_tool_definitions
from app.tools.executor import ToolExecutor
from app.tools.registry import ToolRegistry


class ScenarioRouter:
    """按场景脚本返回模型决策，同时保留模型真实收到的 Observation。"""

    def __init__(self, responses: list[LLMResponse]) -> None:
        self.responses = list(responses)
        self.requests: list[GenerationRequest] = []

    def select_model(self, *, scenario="default", requested_model=None) -> str:
        return requested_model or "scenario-model"

    async def generate(self, request: GenerationRequest, **kwargs: Any) -> LLMResponse:
        self.requests.append(request)
        return self.responses.pop(0)


class ScenarioKnowledgeGateway:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def search(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {
            "knowledge_base_id": str(kwargs["knowledge_base_id"]),
            "query": kwargs["query"],
            "context": "[S1] 对账存在差异时，应核对重复支付并执行人工复核。",
            "sources": [
                {
                    "source_id": "S1",
                    "document_id": str(uuid4()),
                    "chunk_id": str(uuid4()),
                    "filename": "reconciliation-rules.md",
                    "content_excerpt": "对账存在差异时，应核对重复支付并执行人工复核。",
                }
            ],
            "retrieved_count": 1,
            "included_count": 1,
            "rerank_status": "skipped",
        }


def response(
    *, text: str = "", calls: tuple[ToolCall, ...] = (), response_id: str = "r"
) -> LLMResponse:
    return LLMResponse(
        text=text,
        model="scenario-model",
        provider_response_id=response_id,
        provider_request_id=None,
        usage=TokenUsage(10, 5, 15),
        tool_calls=calls,
        output_items=tuple(
            {
                "type": "function_call",
                "call_id": call.call_id,
                "name": call.name,
                "arguments": call.arguments,
            }
            for call in calls
        ),
    )


def build_runtime(
    responses: list[LLMResponse], gateway: ScenarioKnowledgeGateway
) -> tuple[AgentRuntime, ScenarioRouter]:
    registry = ToolRegistry()
    for definition in business_tool_definitions(knowledge_gateway=gateway):
        registry.register(definition)
    router = ScenarioRouter(responses)
    executor = AgentExecutor(
        router=router,  # type: ignore[arg-type]
        registry=registry,
        tool_executor=ToolExecutor(registry, timeout_seconds=1),
    )
    return (
        AgentRuntime(executor=executor, controller=ExecutionController()),
        router,
    )


def context(*tools: str) -> AgentContext:
    return AgentContext(
        user_id="scenario-user",
        original_input="执行企业订单与对账分析",
        allowed_tool_names=tools,
    )


def observations(request: GenerationRequest) -> list[dict[str, Any]]:
    return [
        json.loads(str(item["output"]))
        for item in request.input
        if item.get("type") == "function_call_output"
    ]


async def test_scenario_one_agent_queries_yesterday_order_count() -> None:
    gateway = ScenarioKnowledgeGateway()
    runtime, router = build_runtime(
        [
            response(
                calls=(
                    ToolCall(
                        "count-call",
                        "query_order_count",
                        '{"date":"2026-11-23"}',
                    ),
                )
            ),
            response(text="昨日订单总数查询完成；结果来自明确标记的 Mock 数据源。"),
        ],
        gateway,
    )

    result = await runtime.run(
        context=context("query_order_count"), request_id="scenario-one"
    )

    assert result.status is AgentStatus.COMPLETED
    assert result.tool_call_count == 1
    tool_result = observations(router.requests[1])[0]["result"]
    assert tool_result["order_count"] > 0
    assert tool_result["data_source"] == "mock"
    assert "不代表真实生产" in tool_result["mock_notice"]


async def test_scenario_two_agent_queries_count_and_amount_in_one_round() -> None:
    gateway = ScenarioKnowledgeGateway()
    runtime, router = build_runtime(
        [
            response(
                calls=(
                    ToolCall("count", "query_order_count", '{"date":"2026-11-23"}'),
                    ToolCall("amount", "query_order_amount", '{"date":"2026-11-23"}'),
                )
            ),
            response(text="昨日订单数量和总金额已汇总，两个结果均来自 Mock 数据源。"),
        ],
        gateway,
    )

    result = await runtime.run(
        context=context("query_order_count", "query_order_amount"),
        request_id="scenario-two",
    )

    values = observations(router.requests[1])
    assert result.status is AgentStatus.COMPLETED
    assert result.tool_call_count == 2
    assert values[0]["result"]["order_count"] > 0
    assert float(values[1]["result"]["total_amount"]) > 0
    assert [item["result"]["data_source"] for item in values] == ["mock", "mock"]


async def test_scenario_three_reconciliation_analysis_uses_rag_and_keeps_citation() -> None:
    knowledge_base_id = uuid4()
    gateway = ScenarioKnowledgeGateway()
    runtime, router = build_runtime(
        [
            response(
                calls=(
                    ToolCall("count", "query_order_count", '{"date":"2026-11-23"}'),
                    ToolCall("amount", "query_order_amount", '{"date":"2026-11-23"}'),
                    ToolCall(
                        "status",
                        "query_reconciliation_status",
                        '{"date":"2026-11-23"}',
                    ),
                ),
                response_id="orders",
            ),
            response(
                calls=(
                    ToolCall(
                        "rules",
                        "knowledge_search",
                        json.dumps(
                            {
                                "query": "订单对账异常的原因分析与处理规则",
                                "knowledge_base_id": str(knowledge_base_id),
                            },
                            ensure_ascii=False,
                        ),
                    ),
                ),
                response_id="rules",
            ),
            response(
                text=(
                    "# 对账分析报告\n\n"
                    "订单数量、金额和对账状态已核验。异常应重点排查重复支付，"
                    "并按规则执行人工复核 [S1]。订单数据来自 Mock，不代表生产数据。"
                ),
                response_id="report",
            ),
        ],
        gateway,
    )

    result = await runtime.run(
        context=context(
            "query_order_count",
            "query_order_amount",
            "query_reconciliation_status",
            "knowledge_search",
        ),
        request_id="scenario-three",
    )

    order_observations = observations(router.requests[1])
    rag_observation = observations(router.requests[2])[-1]["result"]
    assert result.status is AgentStatus.COMPLETED
    assert result.tool_call_count == 4
    assert len(order_observations) == 3
    assert gateway.calls[0]["owner_id"] == "scenario-user"
    assert gateway.calls[0]["knowledge_base_id"] == knowledge_base_id
    assert rag_observation["sources"][0]["source_id"] == "S1"
    assert "[S1]" in rag_observation["context"]
    assert result.final_answer is not None and "[S1]" in result.final_answer
    assert result.final_answer.startswith("# 对账分析报告")
