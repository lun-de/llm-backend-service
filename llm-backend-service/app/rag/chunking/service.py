"""Chunk 策略编排与共同结果校验。"""

from app.rag.chunking.factory import ChunkSplitterFactory
from app.rag.types import ChunkConfig, ChunkDraft, DocumentContent


class ChunkService:
    def __init__(self, factory: ChunkSplitterFactory | None = None) -> None:
        self.factory = factory or ChunkSplitterFactory()

    def split(self, content: DocumentContent, config: ChunkConfig) -> list[ChunkDraft]:
        return self.factory.get(config.strategy).split(content, config)
