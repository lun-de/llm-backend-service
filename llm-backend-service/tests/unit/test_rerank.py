from uuid import uuid4

import pytest

from app.core.exceptions import AppError
from app.rag.retrieval.types import RetrievalResult
from app.rag.rerank.base import BaseReranker
from app.rag.rerank.noop import NoOpReranker
from app.rag.rerank.types import RerankItem, RerankResult


def candidate(score: float) -> RetrievalResult:
    return RetrievalResult(
        chunk_id=uuid4(),
        document_id=uuid4(),
        knowledge_base_id=uuid4(),
        filename="manual.md",
        file_type="markdown",
        chunk_index=0,
        content="content",
        token_count=3,
        metadata={},
        retrieval_score=score,
    )


async def test_noop_reranker_preserves_order_and_does_not_invent_scores() -> None:
    candidates = [candidate(0.9), candidate(0.7), candidate(0.5)]

    result = await NoOpReranker().rerank(query="question", candidates=candidates, limit=2)

    assert [item.candidate for item in result.items] == candidates[:2]
    assert [item.original_rank for item in result.items] == [1, 2]
    assert [item.reranked_rank for item in result.items] == [1, 2]
    assert [item.rerank_score for item in result.items] == [None, None]
    assert result.applied is False
    assert result.provider == "none"


def test_reranker_validation_rejects_unknown_or_fake_scored_results() -> None:
    candidates = [candidate(0.9)]
    invalid = RerankResult(
        items=[RerankItem(candidate=candidate(0.8), original_rank=1, reranked_rank=1, rerank_score=None)],
        applied=False,
        provider="none",
    )
    with pytest.raises(AppError) as unknown:
        BaseReranker.validate_result(candidates, invalid, limit=1)
    assert unknown.value.code == "RERANK_RESULT_INVALID"

    fake_score = RerankResult(
        items=[RerankItem(candidate=candidates[0], original_rank=1, reranked_rank=1, rerank_score=0.8)],
        applied=False,
        provider="none",
    )
    with pytest.raises(AppError) as scored:
        BaseReranker.validate_result(candidates, fake_score, limit=1)
    assert scored.value.code == "RERANK_RESULT_INVALID"
