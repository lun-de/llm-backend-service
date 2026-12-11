"""Chunk 查询响应；Phase 9.3 暂不包含 embedding。"""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class DocumentChunkView(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    document_id: UUID
    knowledge_base_id: UUID
    chunk_index: int
    content: str
    token_count: int
    metadata: dict[str, Any] = Field(validation_alias="chunk_metadata")
    created_at: datetime


class DocumentChunkList(BaseModel):
    items: list[DocumentChunkView]
    total: int
