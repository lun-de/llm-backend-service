"""受限批量运行 RAG，并汇总确定性指标。"""

from statistics import fmean

from app.core.config import Settings
from app.core.exceptions import AppError
from app.rag.evaluation.dataset import EvaluationDatasetLoader
from app.rag.evaluation.metrics import evaluate_citations, evaluate_retrieval
from app.rag.service import RAGService
from app.schemas.evaluation import (
    DeterministicEvaluationView,
    JudgeEvaluationView,
    RAGEvaluationAggregate,
    RAGEvaluationCase,
    RAGEvaluationCaseResult,
    RAGEvaluationRequest,
    RAGEvaluationResponse,
)
from app.schemas.rag import RAGChatRequest


def _optional_mean(values: list[float | None]) -> float | None:
    evaluated = [value for value in values if value is not None]
    return None if not evaluated else fmean(evaluated)


class RAGEvaluationService:
    """逐题执行检索和 RAG 问答，不把评估状态写入生产业务表。"""

    def __init__(
        self,
        *,
        rag: RAGService,
        datasets: EvaluationDatasetLoader,
        settings: Settings,
    ) -> None:
        self.rag = rag
        self.datasets = datasets
        self.settings = settings

    def _cases(self, request: RAGEvaluationRequest) -> list[RAGEvaluationCase]:
        cases = (
            self.datasets.load(request.dataset_name)
            if request.dataset_name is not None
            else list(request.cases or [])
        )
        if not cases:
            raise AppError("RAG_EVALUATION_CASES_EMPTY", "Evaluation cases cannot be empty")
        if len(cases) > self.settings.rag_evaluation_max_cases:
            raise AppError(
                "RAG_EVALUATION_CASE_LIMIT_EXCEEDED",
                "Evaluation case count exceeds the deployment limit",
                status_code=422,
                details={"max_cases": self.settings.rag_evaluation_max_cases},
            )
        case_ids = [case.case_id for case in cases]
        if len(case_ids) != len(set(case_ids)):
            raise AppError(
                "RAG_EVALUATION_CASE_ID_DUPLICATED",
                "Evaluation case IDs must be unique",
                status_code=422,
            )
        return cases

    async def run(
        self, *, user_id: str, request: RAGEvaluationRequest, tenant_id: str = "dev-tenant"
    ) -> RAGEvaluationResponse:
        cases = self._cases(request)
        top_k = request.top_k or self.settings.rag_retrieval_default_top_k
        threshold = (
            request.similarity_threshold
            if request.similarity_threshold is not None
            else self.settings.rag_retrieval_default_similarity_threshold
        )
        results: list[RAGEvaluationCaseResult] = []
        for case in cases:
            # 一次线上同款 RAG 调用同时返回回答和其真实检索轨迹，确保
            # Recall/MRR 衡量模型本次实际看到的候选，不执行第二次检索。
            response, retrieval = await self.rag.ask_with_trace(
                user_id=user_id,
                tenant_id=tenant_id,
                request=RAGChatRequest(
                    knowledge_base_id=request.knowledge_base_id,
                    question=case.question,
                    top_k=top_k,
                    similarity_threshold=threshold,
                    model=request.model,
                    temperature=request.temperature,
                    max_output_tokens=request.max_output_tokens,
                ),
            )
            retrieval_metric = evaluate_retrieval(
                retrieval.results,
                expected_chunk_ids=case.expected_chunk_ids,
                expected_document_ids=case.expected_document_ids,
                expected_content_markers=case.expected_content_markers,
            )
            citation_metric = evaluate_citations(response, retrieval.results)
            deterministic = DeterministicEvaluationView(
                recall_at_k=retrieval_metric.recall_at_k,
                hit_rate_at_k=retrieval_metric.hit_rate_at_k,
                reciprocal_rank=retrieval_metric.reciprocal_rank,
                citation_validity=citation_metric.validity,
                citation_source_accuracy=citation_metric.source_accuracy,
                matched_expectations=retrieval_metric.matched_expectations,
                expectation_count=retrieval_metric.expectation_count,
                valid_citation_count=citation_metric.valid_count,
                invalid_citation_count=citation_metric.invalid_count,
            )
            results.append(
                RAGEvaluationCaseResult(
                    case_id=case.case_id,
                    question=case.question,
                    answer=response.answer,
                    model=response.model,
                    retrieved_chunk_ids=[item.chunk_id for item in retrieval.results],
                    sources=response.sources,
                    deterministic=deterministic,
                    judge=JudgeEvaluationView(
                        status="not_evaluated",
                        reason="No real Judge provider is configured",
                    ),
                    timing=response.timing,
                )
            )
        return RAGEvaluationResponse(
            knowledge_base_id=request.knowledge_base_id,
            dataset_name=request.dataset_name,
            top_k=top_k,
            similarity_threshold=threshold,
            cases=results,
            aggregate=RAGEvaluationAggregate(
                case_count=len(results),
                recall_at_k=fmean(item.deterministic.recall_at_k for item in results),
                hit_rate_at_k=fmean(item.deterministic.hit_rate_at_k for item in results),
                mrr=fmean(item.deterministic.reciprocal_rank for item in results),
                citation_validity=_optional_mean(
                    [item.deterministic.citation_validity for item in results]
                ),
                citation_source_accuracy=_optional_mean(
                    [item.deterministic.citation_source_accuracy for item in results]
                ),
                judge_status="not_evaluated",
            ),
        )
