"""句子边界优先的固定大小切分。"""

from app.rag.chunking.base import BaseChunkSplitter
from app.rag.types import ChunkConfig, ChunkDraft, DocumentBlock, DocumentContent


class FixedSizeChunkSplitter(BaseChunkSplitter):
    def split(self, content: DocumentContent, config: ChunkConfig) -> list[ChunkDraft]:
        self.validate_config(config)
        drafts: list[ChunkDraft] = []
        current_text = ""
        current_blocks: list[DocumentBlock] = []

        def flush() -> None:
            nonlocal current_text, current_blocks
            if current_text.strip():
                drafts.append(
                    self.draft(
                        index=len(drafts), text=current_text, title=content.title,
                        blocks=current_blocks, strategy="fixed_size",
                    )
                )
            current_text, current_blocks = "", []

        for block in content.blocks:
            remaining = block.text.strip()
            while remaining:
                separator = "\n" if current_text else ""
                candidate = f"{current_text}{separator}{remaining}"
                if self.estimator.estimate(candidate) <= config.chunk_size:
                    current_text = candidate
                    if block not in current_blocks:
                        current_blocks.append(block)
                    break
                available = config.chunk_size - (
                    self.estimator.estimate(f"{current_text}{separator}") if current_text else 0
                )
                if available <= 0:
                    flush()
                    continue
                hard_end = self.largest_prefix(remaining, available)
                if hard_end <= 0:
                    flush()
                    continue
                end = self.preferred_boundary(remaining, hard_end)
                piece = remaining[:end].strip()
                if piece:
                    current_text = f"{current_text}{separator}{piece}"
                    if block not in current_blocks:
                        current_blocks.append(block)
                remaining = remaining[end:].lstrip()
                flush()
        flush()
        self.validate_result(drafts, config)
        return drafts
