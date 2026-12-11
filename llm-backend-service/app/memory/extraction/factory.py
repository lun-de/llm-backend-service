"""进程级 MemoryExtractor 装配。"""

from functools import lru_cache

from app.core.config import get_settings
from app.llm.factory import get_model_router
from app.memory.extraction.extractor import MemoryExtractor


@lru_cache
def get_memory_extractor() -> MemoryExtractor:
    """复用已有 ModelRouter/Provider 的连接池、并发限制和重试策略。"""

    return MemoryExtractor(router=get_model_router(), settings=get_settings())
