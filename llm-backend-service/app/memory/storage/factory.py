"""Memory Storage 的应用装配入口。"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.embedding.factory import build_embedding_service
from app.memory.storage.embedding import MemoryEmbeddingService
from app.memory.storage.service import MemoryStorageService


def build_memory_storage_service(
    session: AsyncSession, settings: Settings
) -> MemoryStorageService:
    """复用 RAG 的本地 Qwen Embedding 能力，不创建第二套向量基础设施。"""

    embedding = MemoryEmbeddingService(
        build_embedding_service(settings),
        provider_name=settings.rag_embedding_provider,
    )
    return MemoryStorageService(session, embedding)
