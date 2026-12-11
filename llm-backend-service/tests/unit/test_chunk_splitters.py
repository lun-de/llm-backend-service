import pytest

from app.core.exceptions import AppError
from app.rag.chunking.fixed import FixedSizeChunkSplitter
from app.rag.chunking.paragraph import ParagraphChunkSplitter
from app.rag.chunking.sliding import SlidingWindowChunkSplitter
from app.rag.types import ChunkConfig, DocumentBlock, DocumentContent


def content(*blocks: DocumentBlock) -> DocumentContent:
    return DocumentContent(title="测试文档", blocks=list(blocks))


def test_fixed_size_is_deterministic_bounded_and_propagates_metadata() -> None:
    source = content(
        DocumentBlock("第一句话。第二句话很长，需要继续切分。", 0, page_number=1, section="介绍"),
        DocumentBlock("第三句话。第四句话。", 1, page_number=2, section="使用"),
    )
    config = ChunkConfig("fixed_size", chunk_size=8, chunk_overlap=0)
    splitter = FixedSizeChunkSplitter()
    first = splitter.split(source, config)
    second = splitter.split(source, config)

    assert first == second
    assert [item.chunk_index for item in first] == list(range(len(first)))
    assert all(item.content.strip() and item.token_count <= 8 for item in first)
    assert first[0].content.endswith("。")
    assert first[0].metadata["page_number"] == 1
    assert {page for item in first for page in item.metadata.get("page_numbers", [])} == {1, 2}


def test_sliding_window_has_overlap_and_advances() -> None:
    source = content(DocumentBlock("abcdefghijklmnopqrstuvwxyz0123456789", 0))
    drafts = SlidingWindowChunkSplitter().split(
        source, ChunkConfig("sliding_window", chunk_size=6, chunk_overlap=2)
    )

    assert len(drafts) >= 2
    assert all(item.token_count <= 6 for item in drafts)
    assert drafts[0].content[-3:] in drafts[1].content
    assert drafts[-1].content.endswith("6789")


def test_sliding_window_does_not_degrade_when_boundary_is_smaller_than_overlap() -> None:
    source = content(DocumentBlock("短句。下一句。第三句。第四句。", 0))
    drafts = SlidingWindowChunkSplitter().split(
        source, ChunkConfig("sliding_window", chunk_size=10, chunk_overlap=9)
    )
    assert len(drafts) <= 4
    assert all(item.token_count <= 10 for item in drafts)


def test_paragraph_combines_short_blocks_and_falls_back_for_long_block() -> None:
    source = content(
        DocumentBlock("短段一", 0, section="A"),
        DocumentBlock("短段二", 1, section="B"),
        DocumentBlock("这是一个明显超过预算的很长自然段。它需要安全地回退固定切分。", 2, section="C"),
    )
    drafts = ParagraphChunkSplitter().split(
        source, ChunkConfig("paragraph", chunk_size=10, chunk_overlap=0)
    )

    assert drafts[0].content == "短段一\n\n短段二"
    assert drafts[0].metadata["sections"] == ["A", "B"]
    assert any(item.metadata.get("fallback") == "fixed_size" for item in drafts[1:])
    assert all(item.token_count <= 10 for item in drafts)


@pytest.mark.parametrize(
    "config",
    [
        ChunkConfig("fixed_size", 0, 0),
        ChunkConfig("fixed_size", 10, -1),
        ChunkConfig("sliding_window", 10, 10),
    ],
)
def test_invalid_chunk_config_is_rejected(config: ChunkConfig) -> None:
    with pytest.raises(AppError) as caught:
        FixedSizeChunkSplitter().split(content(DocumentBlock("text", 0)), config)
    assert caught.value.code == "CHUNK_CONFIG_INVALID"


def test_empty_document_never_generates_empty_chunk() -> None:
    with pytest.raises(AppError) as caught:
        FixedSizeChunkSplitter().split(
            content(DocumentBlock("   ", 0)), ChunkConfig("fixed_size", 10, 0)
        )
    assert caught.value.code == "CHUNK_EMPTY"
