"""与具体模型 SDK 解耦的 Embedding 响应。"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class EmbeddingResponse:
    """一次单条或批量向量化的标准结果。"""

    vectors: list[list[float]]
    model: str
    dimension: int
    usage_tokens: int = 0
