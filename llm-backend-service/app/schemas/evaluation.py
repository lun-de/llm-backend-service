"""Phase 9.8 RAG Evaluation API 契约。"""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.rag import RAGSourceView, RAGTimingView


class RAGEvaluationCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=10_000)
    expected_chunk_ids: list[UUID] = Field(default_factory=list, max_length=100)
    expected_document_ids: list[UUID] = Field(default_factory=list, max_length=100)
    expected_content_markers: list[str] = Field(default_factory=list, max_length=100)
    reference_answer: str | None = Field(default=None, max_length=20_000)

    @field_validator("case_id", "question")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("value cannot be blank")
        return normalized

    @field_validator("expected_content_markers")
    @classmethod
    def normalize_markers(cls, values: list[str]) -> list[str]:
        normalized = list(dict.fromkeys(value.strip() for value in values if value.strip()))
        return normalized

    @model_validator(mode="after")
    def require_expectation(self) -> "RAGEvaluationCase":
        if not (
            self.expected_chunk_ids
            or self.expected_document_ids
            or self.expected_content_markers
        ):
            raise ValueError("at least one expected retrieval target is required")
        return self


class RAGEvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_base_id: UUID
    dataset_name: str | None = Field(default=None, min_length=1, max_length=64)
    cases: list[RAGEvaluationCase] | None = None
    top_k: int | None = Field(default=None, ge=1, le=100)
    similarity_threshold: float | None = Field(default=None, ge=-1.0, le=1.0)
    model: str | None = Field(default=None, min_length=1, max_length=128)
    temperature: float | None = Field(default=0, ge=0, le=2)
    max_output_tokens: int | None = Field(default=None, ge=1, le=100_000)

    @model_validator(mode="after")
    def select_one_case_source(self) -> "RAGEvaluationRequest":
        if (self.dataset_name is None) == (self.cases is None):
            raise ValueError("provide exactly one of dataset_name or cases")
        if self.cases is not None and not self.cases:
            raise ValueError("cases cannot be empty")
        return self


class DeterministicEvaluationView(BaseModel):
    recall_at_k: float
    hit_rate_at_k: float
    reciprocal_rank: float
    citation_validity: float | None
    citation_source_accuracy: float | None
    matched_expectations: int
    expectation_count: int
    valid_citation_count: int
    invalid_citation_count: int


class JudgeEvaluationView(BaseModel):
    status: Literal["not_evaluated", "evaluated"]
    judge_model: str | None = None
    prompt_version: str | None = None
    answer_relevance: float | None = None
    faithfulness: float | None = None
    citation_support: float | None = None
    reason: str | None = None


class RAGEvaluationCaseResult(BaseModel):
    case_id: str
    question: str
    answer: str
    model: str | None
    retrieved_chunk_ids: list[UUID]
    sources: list[RAGSourceView]
    deterministic: DeterministicEvaluationView
    judge: JudgeEvaluationView
    timing: RAGTimingView


class RAGEvaluationAggregate(BaseModel):
    case_count: int
    recall_at_k: float
    hit_rate_at_k: float
    mrr: float
    citation_validity: float | None
    citation_source_accuracy: float | None
    judge_status: Literal["not_evaluated", "evaluated"]


class RAGEvaluationResponse(BaseModel):
    knowledge_base_id: UUID
    dataset_name: str | None
    top_k: int
    similarity_threshold: float
    cases: list[RAGEvaluationCaseResult]
    aggregate: RAGEvaluationAggregate
