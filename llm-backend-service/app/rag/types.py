"""文档解析器之间共享的稳定领域类型。"""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class DocumentBlock:
    """可追溯到页码或章节的一段规范化文本。"""

    text: str
    block_index: int
    page_number: int | None = None
    section: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DocumentContent:
    """统一解析结果；后续 Phase 9.3 将以 blocks 作为切分输入。"""

    title: str
    blocks: list[DocumentBlock]


@dataclass(frozen=True, slots=True)
class ChunkConfig:
    """知识库创建时冻结的切分参数，大小和重叠均按估算 Token 计。"""

    strategy: str
    chunk_size: int
    chunk_overlap: int = 0


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    """尚未分配数据库 ID 的确定性 Chunk。"""

    chunk_index: int
    content: str
    token_count: int
    metadata: dict[str, Any]
