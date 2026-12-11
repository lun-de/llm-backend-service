"""Agent 最终答案引用补全测试。"""

from app.agent.core import AgentToolResult, attach_tool_citations


def knowledge_result(sources) -> AgentToolResult:
    return AgentToolResult(
        tool_call_id="knowledge-call",
        tool_name="knowledge_search",
        success=True,
        data={"sources": sources},
        execution_time_ms=1,
        result_summary="知识检索完成",
    )


def test_attaches_only_missing_verified_knowledge_sources() -> None:
    answer = attach_tool_citations(
        "根据规则需要人工复核 [S1]。",
        (
            knowledge_result(
                [
                    {"source_id": "S1", "filename": "rule-one.md"},
                    {"source_id": "S2", "filename": "rule-two.md\nunsafe-line"},
                    {"source_id": "invalid", "filename": "ignored.md"},
                ]
            ),
        ),
    )

    assert answer.count("[S1]") == 1
    assert "- [S2] rule-two.md unsafe-line" in answer
    assert "rule-two.md\n" not in answer
    assert "invalid" not in answer


def test_does_not_invent_sources_for_non_knowledge_or_empty_results() -> None:
    non_knowledge = AgentToolResult(
        tool_call_id="order-call",
        tool_name="query_order_count",
        success=True,
        data={"sources": [{"source_id": "S1", "filename": "fake.md"}]},
        execution_time_ms=1,
        result_summary="订单查询完成",
    )

    assert attach_tool_citations("订单查询完成。", (non_knowledge,)) == "订单查询完成。"
    assert attach_tool_citations("没有检索结果。", (knowledge_result([]),)) == "没有检索结果。"
