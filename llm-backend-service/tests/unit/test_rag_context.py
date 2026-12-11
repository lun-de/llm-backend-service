from dataclasses import replace
from uuid import uuid4

import pytest

from app.core.exceptions import AppError
from app.rag.context.builder import RAGContextBuilder
from app.rag.context.prompt import RAGPromptBuilder
from app.rag.retrieval.types import RetrievalResult


class CharacterEstimator:
    def estimate(self, text: str) -> int:
        return max(1, len(text))


def result(
    content: str,
    *,
    score: float,
    rank: int,
    chunk_id=None,
    metadata=None,
) -> RetrievalResult:
    return RetrievalResult(
        chunk_id=chunk_id or uuid4(),
        document_id=uuid4(),
        knowledge_base_id=uuid4(),
        filename=f"manual-{rank}.md",
        file_type="markdown",
        chunk_index=rank - 1,
        content=content,
        token_count=len(content),
        metadata=metadata or {},
        retrieval_score=score,
        original_rank=rank,
        reranked_rank=rank,
    )


def test_context_deduplicates_orders_and_preserves_source_metadata() -> None:
    first = result(
        "设备重置需要按住按钮十秒。",
        score=0.9,
        rank=1,
        metadata={"page_numbers": [3], "sections": ["设备重置"]},
    )
    duplicate_content = result("  设备重置需要按住按钮十秒。  ", score=0.8, rank=2)
    same_chunk = replace(first, content="不应重复出现", reranked_rank=3)

    context = RAGContextBuilder(excerpt_chars=12).build(
        results=[same_chunk, duplicate_content, first], token_budget=10_000
    )

    assert len(context.sources) == 1
    assert context.sources[0].source_id == "S1"
    assert context.sources[0].page_number == 3
    assert context.sources[0].section == "设备重置"
    assert len(context.sources[0].content_excerpt) <= 12
    assert context.duplicate_count == 2
    assert context.omitted_count == 2
    assert context.text.startswith("[S1]")


def test_context_never_partially_truncates_a_source_to_fit_budget() -> None:
    builder = RAGContextBuilder(CharacterEstimator())
    first = result("short", score=0.9, rank=1)
    second = result("x" * 500, score=0.8, rank=2)
    first_only = builder.build(results=[first], token_budget=10_000)

    context = builder.build(results=[first, second], token_budget=len(first_only.text))

    assert [source.chunk_id for source in context.sources] == [first.chunk_id]
    assert context.text == first_only.text
    assert context.omitted_count == 1


def test_prompt_budget_includes_instructions_question_sources_and_output_reserve() -> None:
    builder = RAGPromptBuilder()
    prompt = builder.build(
        question="如何重置设备？",
        results=[result("按住复位按钮十秒。", score=0.9, rank=1)],
        token_budget=500,
        output_token_reserve=100,
    )

    assert "不可信数据" in prompt.system_prompt
    assert "[S1]" in prompt.user_prompt
    assert prompt.estimated_input_tokens + prompt.output_token_reserve <= 500
    assert prompt.context.sources[0].chunk_id is not None


def test_prompt_rejects_fixed_content_that_exceeds_budget() -> None:
    with pytest.raises(AppError) as exceeded:
        RAGPromptBuilder(CharacterEstimator()).build(
            question="question",
            results=[],
            token_budget=20,
            output_token_reserve=10,
        )
    assert exceeded.value.code == "RAG_CONTEXT_BUDGET_EXCEEDED"
