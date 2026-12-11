"""所有模型 Provider 都必须实现的抽象接口。"""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from app.llm.types import GenerationRequest, LLMResponse, StreamEvent


class LLMProvider(ABC):
    """Service 与 ModelRouter 依赖的最小 Provider 契约。"""

    @abstractmethod
    async def generate(self, request: GenerationRequest) -> LLMResponse:
        """执行一次非流式模型调用。"""

        raise NotImplementedError

    @abstractmethod
    def stream(self, request: GenerationRequest) -> AsyncIterator[StreamEvent]:
        """返回异步事件流；取消时实现方必须释放上游连接。"""

        raise NotImplementedError
