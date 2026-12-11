"""只允许模型引用本次 Context 中真实存在的 Source ID。"""

import re
from dataclasses import dataclass

from app.rag.context.types import RAGSource

_CITATION = re.compile(r"\[S\d+\]")


@dataclass(frozen=True, slots=True)
class CitationFilterResult:
    text: str
    sources: list[RAGSource]
    invalid_count: int


def filter_citations(text: str, sources: list[RAGSource]) -> CitationFilterResult:
    """删除未知引用并按首次出现顺序返回后端真实 Source。"""

    source_map = {f"[{source.source_id}]": source for source in sources}
    selected: list[RAGSource] = []
    seen = set()
    invalid_count = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal invalid_count
        token = match.group(0)
        source = source_map.get(token)
        if source is None:
            invalid_count += 1
            return ""
        if source.source_id not in seen:
            seen.add(source.source_id)
            selected.append(source)
        return token

    return CitationFilterResult(
        text=_CITATION.sub(replace, text).strip(),
        sources=selected,
        invalid_count=invalid_count,
    )


class CitationStreamFilter:
    """跨 delta 缓冲方括号片段，避免把未知 `[S#]` 提前发给客户端。"""

    def __init__(self, sources: list[RAGSource]) -> None:
        self.source_map = {f"[{source.source_id}]": source for source in sources}
        self.buffer = ""
        self.selected: list[RAGSource] = []
        self.seen = set()
        self.invalid_count = 0

    def feed(self, delta: str) -> str:
        self.buffer += delta
        output: list[str] = []
        while self.buffer:
            start = self.buffer.find("[")
            if start < 0:
                output.append(self.buffer)
                self.buffer = ""
                break
            output.append(self.buffer[:start])
            self.buffer = self.buffer[start:]
            end = self.buffer.find("]")
            if end < 0:
                # 普通未闭合方括号不能无限阻塞或无限占用内存。
                if len(self.buffer) > 64:
                    output.append(self.buffer[0])
                    self.buffer = self.buffer[1:]
                    continue
                break
            token = self.buffer[: end + 1]
            self.buffer = self.buffer[end + 1 :]
            if not _CITATION.fullmatch(token):
                output.append(token)
                continue
            source = self.source_map.get(token)
            if source is None:
                self.invalid_count += 1
                continue
            output.append(token)
            if source.source_id not in self.seen:
                self.seen.add(source.source_id)
                self.selected.append(source)
        return "".join(output)

    def finish(self) -> str:
        remaining = self.buffer
        self.buffer = ""
        return remaining
