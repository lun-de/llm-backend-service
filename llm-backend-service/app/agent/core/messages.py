"""Agent 执行过程中的 Provider 无关消息快照。"""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator


class AgentMessageKind(StrEnum):
    """区分用户输入、Provider 输出和工具 Observation。"""

    INPUT = "input"
    PROVIDER_OUTPUT = "provider_output"
    TOOL_OUTPUT = "tool_output"


class AgentMessage(BaseModel):
    """一条 Agent 执行消息。

    `payload` 用于保存后续 Function Calling 所需的稳定领域数据，不保存 SDK 对象。
    普通文本使用 `content`；Provider/Tool 结构项使用 JSON `payload`。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: AgentMessageKind
    role: str | None = Field(default=None, min_length=1, max_length=32)
    content: str | None = Field(default=None, max_length=100_000)
    payload: dict[str, JsonValue] | None = None

    @model_validator(mode="after")
    def require_content_or_payload(self) -> "AgentMessage":
        if self.content is None and self.payload is None:
            raise ValueError("message must contain content or payload")
        if self.content is not None and not self.content.strip():
            raise ValueError("message content cannot be blank")
        return self
