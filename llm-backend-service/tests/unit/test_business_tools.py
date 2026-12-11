"""Phase 10.7 业务工具、Mock 标识、RAG 来源和权限继承测试。"""

from typing import Any
from uuid import uuid4

from app.core.config import Settings
from app.core.exceptions import AppError
from app.llm.types import ToolCall
from app.rag.context.builder import RAGContextBuilder
from app.rag.retrieval.types import RetrievalResult, RetrievalSearchResult
from app.rag.services.knowledge_search_service import KnowledgeSearchService
from app.tools.business import business_tool_definitions
from app.tools.business.knowledge_tools import KnowledgeSearchTool
from app.tools.business.error_collection_tools import ErrorCollectionPatrolTool
from app.tools.executor import ToolExecutor
from app.tools.registry import ToolRegistry
from app.tools.types import ToolContext


class RecordingKnowledgeGateway:
    def __init__(self, result: dict[str, Any] | BaseException) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def search(self, **kwargs) -> dict[str, Any]:
        self.calls.append(kwargs)
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


def registry(gateway: RecordingKnowledgeGateway) -> ToolRegistry:
    value = ToolRegistry()
    for definition in business_tool_definitions(knowledge_gateway=gateway):
        value.register(definition)
    return value


async def test_order_tools_use_repeatable_explicit_mock_repository() -> None:
    gateway = RecordingKnowledgeGateway({})
    tool_registry = registry(gateway)
    executor = ToolExecutor(tool_registry, timeout_seconds=1)
    context = ToolContext(user_id="user-a")
    allowed = {
        "query_order_count",
        "query_order_amount",
        "query_reconciliation_status",
    }
    calls = (
        ToolCall("count", "query_order_count", '{"date":"2026-11-12"}'),
        ToolCall("amount", "query_order_amount", '{"date":"2026-11-12"}'),
        ToolCall(
            "status",
            "query_reconciliation_status",
            '{"date":"2026-11-12"}',
        ),
    )

    first = await executor.execute_many(calls, context=context, allowed_names=allowed)
    second = await executor.execute_many(calls, context=context, allowed_names=allowed)

    assert [item.output for item in first] == [item.output for item in second]
    assert all(item.output["data_source"] == "mock" for item in first)
    assert all("不代表真实生产" in item.output["mock_notice"] for item in first)
    assert first[2].output["exception_count"] >= 0
    assert first[0].output["source_name"] == "deterministic_mock_order_repository"


def test_error_patrol_summarizes_ingest_result_for_model() -> None:
    summary = ErrorCollectionPatrolTool._summarize_ingest_result(
        {
            "total": 66,
            "success": 66,
            "duplicate": 0,
            "failed": 0,
            "items": [
                {"signatureId": 1, "status": "SUCCESS"},
                {"signatureId": 2, "status": "SUCCESS"},
            ],
        }
    )

    assert summary == {
        "total": 66,
        "success": 66,
        "duplicate": 0,
        "failed": 0,
        "signatureIdSample": [1, 2],
    }


async def test_knowledge_tool_inherits_backend_user_and_preserves_sources() -> None:
    knowledge_base_id = uuid4()
    source = {
        "source_id": "S1",
        "document_id": str(uuid4()),
        "chunk_id": str(uuid4()),
        "filename": "reconciliation-rules.md",
        "content_excerpt": "差额大于阈值时需要人工复核。",
    }
    gateway = RecordingKnowledgeGateway(
        {
            "knowledge_base_id": str(knowledge_base_id),
            "query": "对账异常规则",
            "context": "[S1] 差额大于阈值时需要人工复核。",
            "sources": [source],
        }
    )
    tool_registry = registry(gateway)
    result = await ToolExecutor(tool_registry, timeout_seconds=1).execute(
        ToolCall(
            "knowledge",
            "knowledge_search",
            (
                '{"query":"对账异常规则","knowledge_base_id":"'
                f"{knowledge_base_id}" + '"}'
            ),
        ),
        context=ToolContext(user_id="owner-a"),
        allowed_names={"knowledge_search"},
    )

    assert result.success is True
    assert gateway.calls[0]["owner_id"] == "owner-a"
    assert gateway.calls[0]["knowledge_base_id"] == knowledge_base_id
    assert result.output["sources"][0]["source_id"] == "S1"
    assert "[S1]" in result.output["context"]


async def test_knowledge_tool_rejects_forged_owner_and_hides_inaccessible_kb() -> None:
    knowledge_base_id = uuid4()
    denied_gateway = RecordingKnowledgeGateway(
        AppError(
            "KNOWLEDGE_BASE_NOT_FOUND",
            "Knowledge base not found",
            status_code=404,
        )
    )
    tool_registry = ToolRegistry()
    tool_registry.register(KnowledgeSearchTool(denied_gateway))
    executor = ToolExecutor(tool_registry, timeout_seconds=1)

    forged = await executor.execute(
        ToolCall(
            "forged",
            "knowledge_search",
            (
                '{"query":"规则","knowledge_base_id":"'
                f'{knowledge_base_id}","owner_id":"other-user"' + "}"
            ),
        ),
        context=ToolContext(user_id="owner-a"),
        allowed_names={"knowledge_search"},
    )
    denied = await executor.execute(
        ToolCall(
            "denied",
            "knowledge_search",
            '{"query":"规则","knowledge_base_id":"' + str(knowledge_base_id) + '"}',
        ),
        context=ToolContext(user_id="owner-a"),
        allowed_names={"knowledge_search"},
    )

    assert forged.error_code == "TOOL_VALIDATION_ERROR"
    assert denied.error_code == "TOOL_PERMISSION_DENIED"
    assert "not found" not in (denied.error_message or "").lower()
    assert denied_gateway.calls[0]["owner_id"] == "owner-a"


class StubRetrievalService:
    def __init__(self, result: RetrievalSearchResult) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def search(self, **kwargs) -> RetrievalSearchResult:
        self.calls.append(kwargs)
        return self.result


async def test_knowledge_search_service_reuses_retrieval_and_builds_citations() -> None:
    knowledge_base_id = uuid4()
    retrieval = StubRetrievalService(
        RetrievalSearchResult(
            results=[
                RetrievalResult(
                    chunk_id=uuid4(),
                    document_id=uuid4(),
                    knowledge_base_id=knowledge_base_id,
                    filename="rules.md",
                    file_type="markdown",
                    chunk_index=0,
                    content="订单差额超过一百元必须人工复核。",
                    token_count=18,
                    metadata={"section": "异常处理"},
                    retrieval_score=0.92,
                    original_rank=1,
                    reranked_rank=1,
                )
            ],
            query_model="qwen3-embedding:0.6b",
            embedding_ms=1,
            vector_search_ms=1,
            rerank_ms=0,
            retrieval_ms=2,
            rerank_applied=False,
            rerank_status="skipped",
            rerank_provider="none",
        )
    )
    service = KnowledgeSearchService(
        retrieval=retrieval,  # type: ignore[arg-type]
        context_builder=RAGContextBuilder(),
        settings=Settings(app_env="test", _env_file=None),
    )

    result = await service.search(
        owner_id="owner-a",
        knowledge_base_id=knowledge_base_id,
        query="对账异常如何处理",
    )

    assert retrieval.calls[0]["owner_id"] == "owner-a"
    assert retrieval.calls[0]["knowledge_base_id"] == knowledge_base_id
    assert result["sources"][0]["source_id"] == "S1"
    assert result["sources"][0]["section"] == "异常处理"
    assert result["sources"][0]["retrieval_score"] == 0.92
    assert result["context"].startswith("[S1]")
    assert result["rerank_status"] == "skipped"


async def test_knowledge_search_service_returns_explicit_empty_sources() -> None:
    retrieval = StubRetrievalService(
        RetrievalSearchResult(
            results=[],
            query_model="qwen3-embedding:0.6b",
            embedding_ms=1,
            vector_search_ms=1,
            rerank_ms=0,
            retrieval_ms=2,
            rerank_applied=False,
            rerank_status="skipped",
            rerank_provider="none",
        )
    )
    service = KnowledgeSearchService(
        retrieval=retrieval,  # type: ignore[arg-type]
        context_builder=RAGContextBuilder(),
        settings=Settings(app_env="test", _env_file=None),
    )

    result = await service.search(
        owner_id="owner-a",
        knowledge_base_id=uuid4(),
        query="不存在的规则",
    )

    assert result["context"] == ""
    assert result["sources"] == []
    assert result["retrieved_count"] == 0
    assert result["included_count"] == 0
