"""测试公共配置：asyncio 后端和每用例隔离的异步内存数据库。"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.db.base import Base
from app.embedding.base import BaseEmbeddingProvider
from app.embedding.service import EmbeddingService
from app.embedding.types import EmbeddingResponse


class StubEmbeddingProvider(BaseEmbeddingProvider):
    """不依赖真实模型的确定性 512 维测试 Provider。"""

    async def embed(self, text: str) -> EmbeddingResponse:
        return await self.embed_batch([text])

    async def embed_batch(self, texts: list[str]) -> EmbeddingResponse:
        vectors = [
            [float((len(text) + index) % 17) / 17 for index in range(512)]
            for text in texts
        ]
        return EmbeddingResponse(vectors, "stub-embedding", 512, len(texts))


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def db_session() -> AsyncSession:
    """为每个测试创建独立 Schema，结束后释放 Engine。"""

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.fixture
def embedding_service() -> EmbeddingService:
    return EmbeddingService(StubEmbeddingProvider(), batch_size=32, dimension=512)
