"""带 Token 重叠的滑动窗口切分，并传播窗口覆盖的 block 元数据。"""

from dataclasses import dataclass

from app.rag.chunking.base import BaseChunkSplitter
from app.rag.types import ChunkConfig, ChunkDraft, DocumentBlock, DocumentContent


@dataclass(frozen=True, slots=True)
class _BlockSpan:
    start: int
    end: int
    block: DocumentBlock


class SlidingWindowChunkSplitter(BaseChunkSplitter):
    def split(self, content: DocumentContent, config: ChunkConfig) -> list[ChunkDraft]:
        self.validate_config(config)
        text, spans = self._join_blocks(content.blocks)
        drafts: list[ChunkDraft] = []
        start = 0
        while start < len(text):
            remaining = text[start:]
            hard_length = self.largest_prefix(remaining, config.chunk_size)
            if hard_length <= 0:
                break
            end = start + self.preferred_boundary(remaining, hard_length)
            raw = text[start:end]
            left_trim = len(raw) - len(raw.lstrip())
            right_trimmed = raw.rstrip()
            actual_start = start + left_trim
            actual_end = start + len(right_trimmed)
            blocks = [span.block for span in spans if span.end > actual_start and span.start < actual_end]
            if right_trimmed.strip():
                drafts.append(
                    self.draft(
                        index=len(drafts), text=right_trimmed, title=content.title,
                        blocks=blocks, strategy="sliding_window",
                    )
                )
            if end >= len(text):
                break
            if config.chunk_overlap == 0:
                next_start = end
            else:
                window = text[start:end]
                suffix_length = self._largest_suffix(window, config.chunk_overlap)
                # 语义边界可能让当前窗口小于 overlap；此时不保留整个窗口，
                # 否则游标只能逐字符推进并导致超长文档切分退化。
                next_start = end if suffix_length >= len(window) else end - suffix_length
            start = max(start + 1, next_start)
            while start < len(text) and text[start].isspace():
                start += 1
        self.validate_result(drafts, config)
        return drafts

    def _largest_suffix(self, text: str, budget: int) -> int:
        low, high = 0, len(text)
        best = 0
        while low <= high:
            middle = (low + high) // 2
            if middle == 0 or self.estimator.estimate(text[-middle:]) <= budget:
                best = middle
                low = middle + 1
            else:
                high = middle - 1
        return best

    @staticmethod
    def _join_blocks(blocks: list[DocumentBlock]) -> tuple[str, list[_BlockSpan]]:
        parts: list[str] = []
        spans: list[_BlockSpan] = []
        cursor = 0
        for block in blocks:
            value = block.text.strip()
            if not value:
                continue
            if parts:
                parts.append("\n\n")
                cursor += 2
            start = cursor
            parts.append(value)
            cursor += len(value)
            spans.append(_BlockSpan(start, cursor, block))
        return "".join(parts), spans
