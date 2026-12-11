"""与厂商无关的 LLM 接入层，对 Service 隐藏 OpenAI SDK 细节。"""

from app.llm.base import LLMProvider
from app.llm.types import GenerationRequest, LLMResponse, StreamEvent, TokenUsage

__all__ = ["LLMProvider", "GenerationRequest", "LLMResponse", "StreamEvent", "TokenUsage"]
