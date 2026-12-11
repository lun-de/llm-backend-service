"""向量存储稳定契约；检索服务不依赖具体数据库。"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID


@dataclass(frozen=True, slots=True)
class VectorSearchFilter:
    """经过 Schema 白名单校验的过滤条件，不能携带任意 SQL。"""

    document_ids: tuple[UUID, ...] = ()
    file_type: str | None = None
    page_number: int | None = None
    section: str | None = None
    # 只能由后端 Security Context 注入，HTTP Schema 不暴露此字段。
    tenant_id: str = "dev-tenant"


@dataclass(frozen=True, slots=True)
class VectorSearchResult:
    chunk_id: UUID
    document_id: UUID
    knowledge_base_id: UUID
    filename: str
    file_type: str
    chunk_index: int
    content: str
    token_count: int
    metadata: dict[str, Any] = field(default_factory=dict)
    distance: float = 0.0
    similarity: float = 0.0


class BaseVectorStore(ABC):
    @abstractmethod
    async def search(
        self,
        *,
        knowledge_base_id: UUID,
        query_vector: list[float],
        limit: int,
        filters: VectorSearchFilter,
    ) -> list[VectorSearchResult]:
        """使用数据库原生向量距离搜索并按相似度降序返回。"""

        raise NotImplementedError
