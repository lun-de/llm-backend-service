"""LLM 层稳定领域类型，避免业务层直接依赖第三方 SDK 对象。"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal, TypeAlias

MessageRole: TypeAlias = Literal["system", "developer", "user", "assistant"]
InputItem: TypeAlias = dict[str, Any]
ModelInput: TypeAlias = str | list[InputItem]


@dataclass(frozen=True, slots=True)
class GenerationRequest:
    """与模型厂商无关的生成参数。"""

    model: str
    input: ModelInput
    instructions: str | None = None
    temperature: float | None = None
    max_output_tokens: int | None = None
    metadata: dict[str, str] = field(default_factory=dict)
    tools: tuple[dict[str, Any], ...] = ()
    tool_choice: str | dict[str, Any] | None = None
    parallel_tool_calls: bool | None = None
    text_format: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Provider 返回的实际输入、输出和总 Token 数。"""

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True, slots=True)
class ToolCall:
    """模型提出的工具调用；Phase 5 才会执行。"""

    call_id: str
    name: str
    arguments: str


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """不泄露 Provider SDK 类型的完整模型响应。"""

    text: str
    model: str
    provider_response_id: str
    provider_request_id: str | None
    usage: TokenUsage
    status: str = "completed"
    tool_calls: tuple[ToolCall, ...] = ()
    output_items: tuple[InputItem, ...] = ()


class StreamEventType(StrEnum):
    """Provider 层统一流事件类型。"""

    START = "start"
    TEXT_DELTA = "text_delta"
    COMPLETED = "completed"


@dataclass(frozen=True, slots=True)
class StreamEvent:
    """Provider 流事件；只有 COMPLETED 事件携带最终 Usage。"""

    type: StreamEventType
    response_id: str | None = None
    delta: str | None = None
    response: LLMResponse | None = None
