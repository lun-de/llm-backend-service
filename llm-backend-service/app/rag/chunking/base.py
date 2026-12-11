"""Chunk Splitter 接口与共享的边界、元数据处理。"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import Any

from app.core.exceptions import AppError
from app.core.token_estimation import HeuristicTokenEstimator, TokenEstimator
from app.rag.types import ChunkConfig, ChunkDraft, DocumentBlock, DocumentContent


class BaseChunkSplitter(ABC):
    """所有策略共享确定性、非空和 Token 上限约束。"""

    def __init__(self, estimator: TokenEstimator | None = None) -> None:
        self.estimator = estimator or HeuristicTokenEstimator()

    @abstractmethod
    def split(self, content: DocumentContent, config: ChunkConfig) -> list[ChunkDraft]:
        """将解析结果转换为连续编号的 Chunk 草稿。"""

    def validate_config(self, config: ChunkConfig) -> None:
        if config.chunk_size <= 0:
            raise AppError("CHUNK_CONFIG_INVALID", "Chunk size must be greater than zero")
        if config.chunk_overlap < 0 or config.chunk_overlap >= config.chunk_size:
            raise AppError(
                "CHUNK_CONFIG_INVALID", "Chunk overlap must be non-negative and smaller than size"
            )

    def largest_prefix(self, text: str, budget: int) -> int:
        """二分查找预算内最长字符前缀，保证中英文都不会超过 Token 上限。"""

        low, high = 1, len(text)
        best = 0
        while low <= high:
            middle = (low + high) // 2
            if self.estimator.estimate(text[:middle]) <= budget:
                best = middle
                low = middle + 1
            else:
                high = middle - 1
        return best

    def preferred_boundary(self, text: str, hard_end: int, start: int = 0) -> int:
        """优先在句末或空白处切分，边界过早时回退到安全字符位置。"""

        if hard_end >= len(text):
            return len(text)
        lower_bound = start + max(1, (hard_end - start) // 2)
        for markers in ("。！？.!?\n", " \t，,；;：:"):
            candidates = [text.rfind(marker, lower_bound, hard_end) for marker in markers]
            boundary = max(candidates, default=-1)
            if boundary >= lower_bound:
                return boundary + 1
        return hard_end

    @staticmethod
    def metadata_for_blocks(
        title: str, blocks: Sequence[DocumentBlock], *, strategy: str
    ) -> dict[str, Any]:
        block_indices = list(dict.fromkeys(block.block_index for block in blocks))
        page_numbers = list(
            dict.fromkeys(block.page_number for block in blocks if block.page_number is not None)
        )
        sections = list(dict.fromkeys(block.section for block in blocks if block.section))
        metadata: dict[str, Any] = {
            "title": title,
            "strategy": strategy,
            "block_indices": block_indices,
        }
        if len(block_indices) == 1:
            metadata["block_index"] = block_indices[0]
        if page_numbers:
            metadata["page_numbers"] = page_numbers
            if len(page_numbers) == 1:
                metadata["page_number"] = page_numbers[0]
        if sections:
            metadata["sections"] = sections
            if len(sections) == 1:
                metadata["section"] = sections[0]
        return metadata

    def draft(
        self,
        *,
        index: int,
        text: str,
        title: str,
        blocks: Sequence[DocumentBlock],
        strategy: str,
    ) -> ChunkDraft:
        normalized = text.strip()
        if not normalized:
            raise AppError("CHUNK_EMPTY", "Chunk splitter generated empty content")
        token_count = self.estimator.estimate(normalized)
        return ChunkDraft(
            chunk_index=index,
            content=normalized,
            token_count=token_count,
            metadata=self.metadata_for_blocks(title, blocks, strategy=strategy),
        )

    def validate_result(self, drafts: list[ChunkDraft], config: ChunkConfig) -> None:
        if not drafts:
            raise AppError("CHUNK_EMPTY", "Document generated no chunks")
        for index, draft in enumerate(drafts):
            if draft.chunk_index != index or not draft.content.strip() or draft.token_count <= 0:
                raise AppError("CHUNK_RESULT_INVALID", "Chunk splitter returned invalid output")
            if draft.token_count > config.chunk_size:
                raise AppError("CHUNK_SIZE_EXCEEDED", "Chunk exceeds configured token budget")
