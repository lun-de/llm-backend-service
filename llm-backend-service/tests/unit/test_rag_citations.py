from uuid import uuid4

from app.rag.citations import CitationStreamFilter, filter_citations
from app.rag.context.types import RAGSource


def source(source_id: str) -> RAGSource:
    return RAGSource(
        source_id=source_id,
        document_id=uuid4(),
        filename="manual.md",
        file_type="markdown",
        chunk_id=uuid4(),
        chunk_index=0,
        page_number=1,
        section="重置",
        content_excerpt="按住按钮十秒",
        retrieval_score=0.9,
        rerank_score=None,
        original_rank=1,
        reranked_rank=1,
    )


def test_filter_citations_removes_unknown_and_returns_used_sources_in_order() -> None:
    first = source("S1")
    second = source("S2")

    result = filter_citations("先看 [S2]，再看 [S999] 和 [S1]，重复 [S2]。", [first, second])

    assert "[S999]" not in result.text
    assert [item.source_id for item in result.sources] == ["S2", "S1"]
    assert result.invalid_count == 1


def test_stream_filter_handles_citations_split_across_deltas() -> None:
    first = source("S1")
    guard = CitationStreamFilter([first])

    output = [guard.feed("答案 [S"), guard.feed("1]，伪造 [S9"), guard.feed("99]。"), guard.finish()]

    assert "".join(output) == "答案 [S1]，伪造 。"
    assert [item.source_id for item in guard.selected] == ["S1"]
    assert guard.invalid_count == 1
