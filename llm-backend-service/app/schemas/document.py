"""文档查询响应；storage_key 属于内部实现，禁止向客户端返回。"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class DocumentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    knowledge_base_id: UUID
    filename: str
    file_type: str
    mime_type: str
    file_size: int
    file_hash: str
    status: str
    error_code: str | None
    error_message: str | None
    attempt_count: int
    chunk_count: int
    processed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class DocumentList(BaseModel):
    items: list[DocumentView]
    limit: int
    offset: int
