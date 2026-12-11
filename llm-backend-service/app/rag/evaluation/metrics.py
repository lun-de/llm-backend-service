"""不依赖模型 Judge 的可重复 RAG 指标。"""

import re
from dataclasses import dataclass
from uuid import UUID

from app.rag.retrieval.types import RetrievalResult
from app.schemas.rag import RAGChatResponse, RAGSourceView

_CITATION = re.compile(r"\[S\d+\]")


@dataclass(frozen=True, slots=True)
class RetrievalMetricResult:
    recall_at_k: float
    hit_rate_at_k: float
    reciprocal_rank: float
    matched_expectations: int
    expectation_count: int


@dataclass(frozen=True, slots=True)
class CitationMetricResult:
    validity: float | None
    source_accuracy: float | None
    valid_count: int
    invalid_count: int
    accurate_source_count: int


def _matches(
    result: RetrievalResult,
    *,
    chunk_ids: set[UUID],
    document_ids: set[UUID],
    content_markers: set[str],
) -> set[tuple[str, str]]:
    """返回当前结果命中的期望项；不同期望类型分别计数。"""

    matched: set[tuple[str, str]] = set()
    if result.chunk_id in chunk_ids:
        matched.add(("chunk", str(result.chunk_id)))
    if result.document_id in document_ids:
        matched.add(("document", str(result.document_id)))
    for marker in content_markers:
        if marker in result.content:
            matched.add(("marker", marker))
    return matched


def evaluate_retrieval(
    results: list[RetrievalResult],
    *,
    expected_chunk_ids: list[UUID],
    expected_document_ids: list[UUID],
    expected_content_markers: list[str],
) -> RetrievalMetricResult:
    """计算 Recall@K、Hit Rate@K 和第一个相关结果的 MRR。"""

    chunk_ids = set(expected_chunk_ids)
    document_ids = set(expected_document_ids)
    content_markers = set(expected_content_markers)
    expectation_count = len(chunk_ids) + len(document_ids) + len(content_markers)
    matched: set[tuple[str, str]] = set()
    first_rank: int | None = None
    for rank, result in enumerate(results, start=1):
        current = _matches(
            result,
            chunk_ids=chunk_ids,
            document_ids=document_ids,
            content_markers=content_markers,
        )
        if current and first_rank is None:
            first_rank = rank
        matched.update(current)
    return RetrievalMetricResult(
        recall_at_k=len(matched) / expectation_count,
        hit_rate_at_k=1.0 if matched else 0.0,
        reciprocal_rank=0.0 if first_rank is None else 1.0 / first_rank,
        matched_expectations=len(matched),
        expectation_count=expectation_count,
    )


def _source_matches(source: RAGSourceView, result: RetrievalResult) -> bool:
    """校验返回来源的身份和定位字段是否与本次真实检索结果一致。"""

    metadata = result.metadata
    page = metadata.get("page_number")
    if page is None and isinstance(metadata.get("page_numbers"), list):
        values = metadata["page_numbers"]
        page = values[0] if values else None
    section = metadata.get("section")
    if section is None and isinstance(metadata.get("sections"), list):
        values = metadata["sections"]
        section = values[0] if values else None
    return (
        source.document_id == result.document_id
        and source.filename == result.filename
        and source.chunk_index == result.chunk_index
        and source.page_number == (page if isinstance(page, int) else None)
        and source.section == (section if isinstance(section, str) else None)
    )


def evaluate_citations(
    response: RAGChatResponse, retrieval_results: list[RetrievalResult]
) -> CitationMetricResult:
    """计算引用白名单有效性和来源字段准确性。

    没有任何引用时返回 None，而不是把“未引用”伪装成 0 分或满分。
    """

    # sources 是去重后的来源列表；Citation Validity 则按回答里引用出现次数计算。
    # 例如 `[S1] ... [S1]` 应计作两次有效引用，而不是一个唯一来源。
    allowed_tokens = {f"[{source.source_id}]" for source in response.sources}
    valid_count = sum(
        1 for token in _CITATION.findall(response.answer) if token in allowed_tokens
    )
    invalid_count = response.invalid_citation_count
    total_citations = valid_count + invalid_count
    validity = None if total_citations == 0 else valid_count / total_citations
    result_map = {item.chunk_id: item for item in retrieval_results}
    accurate = sum(
        1
        for source in response.sources
        if source.chunk_id in result_map
        and _source_matches(source, result_map[source.chunk_id])
    )
    source_accuracy = None if not response.sources else accurate / len(response.sources)
    return CitationMetricResult(
        validity=validity,
        source_accuracy=source_accuracy,
        valid_count=valid_count,
        invalid_count=invalid_count,
        accurate_source_count=accurate,
    )
