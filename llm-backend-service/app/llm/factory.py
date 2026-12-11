"""LLM 对象装配工厂：创建并缓存进程级 Provider 与 ModelRouter。"""

from functools import lru_cache

from app.core.config import get_settings
from app.llm.base import LLMProvider
from app.llm.local_qwen_provider import LocalQwenProvider
from app.llm.model_router import ModelRouter
from app.llm.openai_provider import OpenAIProvider


@lru_cache
def get_openai_provider() -> OpenAIProvider:
    """返回共享连接池和并发信号量的 OpenAI Provider。"""

    return OpenAIProvider(settings=get_settings())


@lru_cache
def get_local_qwen_provider() -> LocalQwenProvider:
    """返回连接本机 Ollama 的 Qwen Provider。"""

    return LocalQwenProvider(settings=get_settings())


def get_llm_provider() -> LLMProvider:
    """根据 LLM_PROVIDER 选择具体 Provider。"""

    settings = get_settings()
    if settings.llm_provider == "local_qwen":
        return get_local_qwen_provider()
    return get_openai_provider()


@lru_cache
def get_model_router() -> ModelRouter:
    """根据集中配置组装场景路由与可选降级模型。"""

    settings = get_settings()
    return ModelRouter(
        get_llm_provider(),
        default_model=settings.default_llm_model,
        routes=settings.llm_model_routes,
        fallback_model=settings.openai_fallback_model,
    )
