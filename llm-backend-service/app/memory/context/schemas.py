"""Memory Context Builder 的不可变输出。"""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class MemoryContext(BaseModel):
    """准备注入 Agent 的安全文本及其可观测摘要。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = ""
    memory_ids: tuple[UUID, ...] = ()
    included_count: int = Field(default=0, ge=0)
    estimated_tokens: int = Field(default=0, ge=0)
    dropped_count: int = Field(default=0, ge=0)
