import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.core.exceptions import AppError
from app.rag.evaluation.dataset import EvaluationDatasetLoader
from app.rag.evaluation.metrics import evaluate_citations, evaluate_retrieval
from app.rag.evaluation.service import RAGEvaluationService
from app.rag.retrieval.types import RetrievalResult, RetrievalSearchResult
from app.schemas.chat import UsageView
from app.schemas.evaluation import RAGEvaluationCase, RAGEvaluationRequest
from app.schemas.rag import RAGChatResponse, RAGSourceView, RAGTimingView
from app.api.v1.rag import get_rag_service
from app.rag.service import RAGService


def retrieval_result(*, content: str, rank: int = 1) -> RetrievalResult:
    return RetrievalResult(
        chunk_id=uuid4(),
        document_id=uuid4(),
        knowledge_base_id=uuid4(),
        filename="manual.md",
        file_type="markdown",
        chunk_index=rank - 1,
        content=content,
        token_count=10,
        metadata={"sections": ["重置"]},
        retrieval_score=0.9,
        original_rank=rank,
        reranked_rank=rank,
    )


def timing() -> RAGTimingView:
    return RAGTimingView(
        embedding_ms=1,
        vector_search_ms=1,
        rerank_ms=0,
        retrieval_ms=2,
        context_ms=1,
        generation_ms=3,
        total_ms=6,
    )


def response_for(result: RetrievalResult) -> RAGChatResponse:
    return RAGChatResponse(
        answer="长按按钮。[S1]",
        model="qwen-test",
        sources=[
            RAGSourceView(
                source_id="S1",
                document_id=result.document_id,
                filename=result.filename,
                file_type=result.file_type,
                chunk_id=result.chunk_id,
                chunk_index=result.chunk_index,
                page_number=None,
                section="重置",
                content_excerpt=result.content,
                retrieval_score=result.retrieval_score,
                rerank_score=None,
                original_rank=1,
                reranked_rank=1,
            )
        ],
        usage=UsageView(input_tokens=10, output_tokens=3, total_tokens=13),
        timing=timing(),
        grounded=True,
        query_model="embedding-test",
        rerank_applied=False,
        rerank_status="skipped",
        rerank_provider="none",
        invalid_citation_count=1,
    )


def test_rag_dependency_returns_service_instead_of_falling_through() -> None:
    settings = Settings(app_env="test", _env_file=None)
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                embedding_service=object(),
                settings=settings,
                metrics=None,
                reranker=object(),
                rag_prompt_builder=object(),
            )
        )
    )
    service = get_rag_service(request, object(), object())
    assert isinstance(service, RAGService)


def test_deterministic_metrics_cover_recall_mrr_and_citation_accuracy() -> None:
    first = retrieval_result(content="无关资料", rank=1)
    second = retrieval_result(content="请长按蓝色按钮 8 秒", rank=2)
    retrieval = evaluate_retrieval(
        [first, second],
        expected_chunk_ids=[second.chunk_id],
        expected_document_ids=[],
        expected_content_markers=["蓝色按钮 8 秒"],
    )
    assert retrieval.recall_at_k == 1
    assert retrieval.hit_rate_at_k == 1
    assert retrieval.reciprocal_rank == 0.5
    assert retrieval.matched_expectations == 2

    repeated = response_for(second).model_copy(
        update={"answer": "先按住按钮 [S1]，再等待重启 [S1]。"}
    )
    citations = evaluate_citations(repeated, [first, second])
    assert citations.validity == pytest.approx(2 / 3)
    assert citations.source_accuracy == 1
    assert citations.valid_count == 2
    assert citations.accurate_source_count == 1


def test_citation_metrics_are_not_evaluated_when_answer_has_no_citations() -> None:
    result = retrieval_result(content="资料")
    response = response_for(result).model_copy(
        update={"sources": [], "invalid_citation_count": 0, "grounded": False}
    )
    citations = evaluate_citations(response, [result])
    assert citations.validity is None
    assert citations.source_accuracy is None


def test_dataset_loader_accepts_valid_cases_and_rejects_path_traversal(tmp_path) -> None:
    (tmp_path / "valid.json").write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "case-1",
                        "question": "如何重置？",
                        "expected_content_markers": ["按钮"],
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    loader = EvaluationDatasetLoader(tmp_path)
    assert loader.load("valid")[0].case_id == "case-1"
    with pytest.raises(AppError) as invalid:
        loader.load("../secret")
    assert invalid.value.code == "RAG_EVALUATION_DATASET_INVALID"


class StubRAG:
    def __init__(self, response: RAGChatResponse, result: RetrievalResult) -> None:
        self.response = response
        self.retrieval = RetrievalSearchResult(
            results=[result],
            query_model="embedding-test",
            embedding_ms=1,
            vector_search_ms=1,
            rerank_ms=0,
            retrieval_ms=2,
        )
        self.calls = []

    async def ask_with_trace(self, **kwargs):
        self.calls.append(kwargs)
        return self.response, self.retrieval


async def test_evaluation_service_runs_bounded_cases_and_marks_judge_unavailable(tmp_path) -> None:
    result = retrieval_result(content="长按蓝色按钮 8 秒")
    rag = StubRAG(response_for(result), result)
    service = RAGEvaluationService(
        rag=rag,
        datasets=EvaluationDatasetLoader(tmp_path),
        settings=Settings(app_env="test", rag_evaluation_max_cases=2, _env_file=None),
    )
    output = await service.run(
        user_id="user-a",
        request=RAGEvaluationRequest(
            knowledge_base_id=uuid4(),
            cases=[
                RAGEvaluationCase(
                    case_id="reset",
                    question="如何重置？",
                    expected_content_markers=["蓝色按钮 8 秒"],
                )
            ],
            top_k=3,
            similarity_threshold=0.1,
        ),
    )
    assert output.aggregate.recall_at_k == 1
    assert output.aggregate.hit_rate_at_k == 1
    assert output.aggregate.mrr == 1
    assert output.aggregate.judge_status == "not_evaluated"
    assert output.cases[0].judge.judge_model is None
    assert rag.calls[0]["request"].temperature == 0
    assert rag.calls[0]["user_id"] == "user-a"


async def test_evaluation_service_rejects_unbounded_batch(tmp_path) -> None:
    result = retrieval_result(content="资料")
    service = RAGEvaluationService(
        rag=StubRAG(response_for(result), result),
        datasets=EvaluationDatasetLoader(tmp_path),
        settings=Settings(app_env="test", rag_evaluation_max_cases=1, _env_file=None),
    )
    cases = [
        RAGEvaluationCase(
            case_id=f"case-{index}",
            question="问题",
            expected_content_markers=["资料"],
        )
        for index in range(2)
    ]
    with pytest.raises(AppError) as exceeded:
        await service.run(
            user_id="user-a",
            request=RAGEvaluationRequest(knowledge_base_id=uuid4(), cases=cases),
        )
    assert exceeded.value.code == "RAG_EVALUATION_CASE_LIMIT_EXCEEDED"
