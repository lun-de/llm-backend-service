"""普通聊天和流式聊天共用的 Pydantic API 契约。"""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from app.llm.types import TokenUsage


class ChatRequest(BaseModel):
    """一次聊天请求；conversation_id 决定消息写入哪个会话。"""

    conversation_id: UUID
    message: str = Field(min_length=1, max_length=20_000)
    system_prompt: str | None = Field(default=None, max_length=20_000)
    model: str | None = Field(default=None, min_length=1, max_length=128)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_output_tokens: int | None = Field(default=None, ge=1, le=100_000)


class UsageView(BaseModel):
    """稳定的 Token Usage 响应格式，不直接暴露 SDK 类型。"""

    input_tokens: int
    output_tokens: int
    total_tokens: int

    @classmethod
    def from_usage(cls, usage: TokenUsage) -> "UsageView":
        return cls(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            total_tokens=usage.total_tokens,
        )


class ChatResponse(BaseModel):
    """完成一次对话后的消息 ID、文本、模型和上下文统计。"""

    conversation_id: UUID
    user_message_id: UUID
    assistant_message_id: UUID
    content: str
    model: str
    usage: UsageView
    context_tokens: int
    truncated_messages: int


class ToolExecutionView(BaseModel):
    """一次工具执行的公开结果，保留 call_id 便于端到端追踪。"""

    call_id: str
    name: str
    success: bool
    output: Any = None
    error_code: str | None = None
    error_message: str | None = None
    execution_time_ms: float = Field(default=0, ge=0)
    result_summary: str = ""
    retryable: bool = False


class ToolChatResponse(ChatResponse):
    """工具增强聊天响应，最终文本之外还返回本次所有工具执行记录。"""

    tool_executions: list[ToolExecutionView]
