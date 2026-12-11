"""按知识库冻结配置选择 Chunk Splitter。"""

from app.core.exceptions import AppError
from app.core.token_estimation import TokenEstimator
from app.rag.chunking.base import BaseChunkSplitter
from app.rag.chunking.fixed import FixedSizeChunkSplitter
from app.rag.chunking.paragraph import ParagraphChunkSplitter
from app.rag.chunking.sliding import SlidingWindowChunkSplitter


class ChunkSplitterFactory:
    def __init__(self, estimator: TokenEstimator | None = None) -> None:
        self._splitters: dict[str, BaseChunkSplitter] = {
            "fixed_size": FixedSizeChunkSplitter(estimator),
            "sliding_window": SlidingWindowChunkSplitter(estimator),
            "paragraph": ParagraphChunkSplitter(estimator),
        }

    def get(self, strategy: str) -> BaseChunkSplitter:
        try:
            return self._splitters[strategy]
        except KeyError as exc:
            raise AppError("CHUNK_STRATEGY_UNSUPPORTED", "Unsupported chunk strategy") from exc
