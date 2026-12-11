"""优先保留自然段的 Chunk 切分；超长段落回退固定大小策略。"""

from app.rag.chunking.base import BaseChunkSplitter
from app.rag.chunking.fixed import FixedSizeChunkSplitter
from app.rag.types import ChunkConfig, ChunkDraft, DocumentBlock, DocumentContent


class ParagraphChunkSplitter(BaseChunkSplitter):
    def split(self, content: DocumentContent, config: ChunkConfig) -> list[ChunkDraft]:
        self.validate_config(config)
        drafts: list[ChunkDraft] = []
        current_parts: list[str] = []
        current_blocks: list[DocumentBlock] = []

        def flush() -> None:
            if not current_parts:
                return
            drafts.append(
                self.draft(
                    index=len(drafts), text="\n\n".join(current_parts), title=content.title,
                    blocks=current_blocks, strategy="paragraph",
                )
            )
            current_parts.clear()
            current_blocks.clear()

        for block in content.blocks:
            paragraph = block.text.strip()
            if not paragraph:
                continue
            if self.estimator.estimate(paragraph) > config.chunk_size:
                flush()
                fallback = FixedSizeChunkSplitter(self.estimator).split(
                    DocumentContent(title=content.title, blocks=[block]),
                    ChunkConfig("fixed_size", config.chunk_size, 0),
                )
                for item in fallback:
                    metadata = dict(item.metadata)
                    metadata["strategy"] = "paragraph"
                    metadata["fallback"] = "fixed_size"
                    drafts.append(
                        ChunkDraft(len(drafts), item.content, item.token_count, metadata)
                    )
                continue
            candidate = "\n\n".join([*current_parts, paragraph])
            if current_parts and self.estimator.estimate(candidate) > config.chunk_size:
                flush()
            current_parts.append(paragraph)
            current_blocks.append(block)
        flush()
        self.validate_result(drafts, config)
        return drafts
