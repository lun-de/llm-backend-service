"""复用项目 EmbeddingService 的 Memory 向量适配层。"""

import math

from app.embedding.service import EmbeddingService
from app.memory.storage.schemas import MemoryEmbedding


class MemoryEmbeddingService:
    """为 Memory 生成 512 维向量，不负责数据库写入。"""

    def __init__(
        self, embedding_service: EmbeddingService, *, provider_name: str
    ) -> None:
        normalized = provider_name.strip()
        if not normalized:
            raise ValueError("embedding provider name cannot be blank")
        if embedding_service.dimension != 512:
            raise ValueError("memory embedding dimension must be 512")
        self.embedding_service = embedding_service
        self.provider_name = normalized

    async def embed(self, content: str) -> MemoryEmbedding:
        result = await self.embedding_service.embed_texts([content])
        vector = result.vectors[0]
        # EmbeddingService 已校验，这里再次封住未来替换实现可能造成的边界漂移。
        if len(vector) != 512 or any(
            not math.isfinite(float(value)) for value in vector
        ):
            raise ValueError("memory embedding must be 512 finite values")
        return MemoryEmbedding(
            vector=tuple(float(value) for value in vector),
            provider=self.provider_name,
            model=result.model,
            dimension=result.dimension,
            usage_tokens=result.usage_tokens,
        )
