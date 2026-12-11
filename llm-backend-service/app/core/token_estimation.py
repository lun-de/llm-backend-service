"""跨 Chat 与 RAG 复用的轻量 Token 预算估算。"""

import math
from typing import Protocol


class TokenEstimator(Protocol):
    """调用前 Token 估算接口，可替换为具体模型的 tokenizer。"""

    def estimate(self, text: str) -> int: ...


class HeuristicTokenEstimator:
    """按 UTF-8 字节数保守估算；Provider Usage 才是最终统计依据。"""

    def estimate(self, text: str) -> int:
        return max(1, math.ceil(len(text.encode("utf-8")) / 3))
