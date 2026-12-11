"""Knowledge Base HTTP 契约；Profile 只由服务端配置生成。"""

from datetime import datetime
from uuid import UUID

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class KnowledgeBaseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=10_000)
    chunk_strategy: Literal["fixed_size", "sliding_window", "paragraph"] | None = None
    chunk_size: int | None = Field(default=None, ge=1, le=100_000)
    chunk_overlap: int | None = Field(default=None, ge=0, le=99_999)

    @model_validator(mode="after")
    def validate_chunk_window(self) -> "KnowledgeBaseCreate":
        if (
            self.chunk_size is not None
            and self.chunk_overlap is not None
            and self.chunk_overlap >= self.chunk_size
        ):
            raise ValueError("chunk_overlap must be smaller than chunk_size")
        return self


class KnowledgeBaseView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: str | None
    embedding_provider: str
    embedding_model: str
    embedding_dimension: int
    chunk_strategy: str
    chunk_size: int
    chunk_overlap: int
    created_at: datetime
    updated_at: datetime


class KnowledgeBaseList(BaseModel):
    items: list[KnowledgeBaseView]
    limit: int
    offset: int
