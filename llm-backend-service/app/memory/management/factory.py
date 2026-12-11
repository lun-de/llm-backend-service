"""Memory Manager 应用装配入口。"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.embedding.factory import build_embedding_service
from app.memory.management.manager import MemoryManager
from app.memory.storage.embedding import MemoryEmbeddingService


def build_memory_manager(session: AsyncSession, settings: Settings) -> MemoryManager:
    embedding = MemoryEmbeddingService(
        build_embedding_service(settings),
        provider_name=settings.rag_embedding_provider,
    )
    return MemoryManager(session, embedding, settings)
