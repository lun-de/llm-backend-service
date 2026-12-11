"""Agent API 的请求、任务、事件和取消响应契约。"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

from app.agent.core import AgentError, AgentResult, AgentStatus, AgentUsage


class AgentRunRequest(BaseModel):
    """启动一次受控 Agent 任务；客户端配额只能收紧服务端上限。"""

    model_config = ConfigDict(extra="forbid")

    input: str = Field(min_length=1, max_length=20_000)
    conversation_id: UUID | None = None
    knowledge_base_id: UUID | None = None
    allowed_tools: list[str] | None = Field(default=None, max_length=100)
    enable_planning: bool = False
    model: str | None = Field(default=None, min_length=1, max_length=128)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_steps: int | None = Field(default=None, ge=1, le=100)
    max_tool_calls: int | None = Field(default=None, ge=1, le=200)
    timeout_seconds: float | None = Field(default=None, gt=0, le=3600)

    @field_validator("input")
    @classmethod
    def normalize_input(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("input cannot be blank")
        return normalized

    @field_validator("allowed_tools")
    @classmethod
    def normalize_tools(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        normalized = [item.strip() for item in value]
        if any(not item for item in normalized):
            raise ValueError("allowed_tools cannot contain blank names")
        if len(set(normalized)) != len(normalized):
            raise ValueError("allowed_tools must be unique")
        return normalized


class AgentRunResult(BaseModel):
    """普通执行接口返回的公开终态。"""

    task_id: UUID
    conversation_id: UUID | None
    status: AgentStatus
    final_answer: str | None
    error: AgentError | None
    current_step: int
    tool_call_count: int
    usage: AgentUsage
    event_count: int
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_result(cls, result: AgentResult) -> "AgentRunResult":
        return cls.model_validate(
            result.model_dump(mode="python", exclude={"user_id"})
        )


class AgentTaskView(BaseModel):
    """任务查询视图，不返回完整 State、Prompt 或工具原始结果。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID | None
    goal: str
    status: AgentStatus
    current_step: int
    tool_call_count: int
    final_answer: str | None
    error_code: str | None
    error_message: str | None
    error_retryable: bool
    input_tokens: int
    output_tokens: int
    total_tokens: int
    resume_allowed: bool
    cancel_requested_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AgentTaskPage(BaseModel):
    """任务中心使用的分页摘要，不包含完整 State 快照。"""

    items: list[AgentTaskView]
    total: int
    limit: int
    offset: int


class AgentEventView(BaseModel):
    """可分页查询、也可通过 SSE 发送的安全事件。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_id: UUID
    request_id: str
    event_type: str
    sequence: int
    step_number: int
    tool_call_id: str | None
    tool_name: str | None
    summary: str
    event_data: dict[str, JsonValue]
    created_at: datetime


class AgentEventPage(BaseModel):
    items: list[AgentEventView]
    after_sequence: int
    limit: int
    next_after_sequence: int


class AgentCancelResult(BaseModel):
    task_id: UUID
    status: AgentStatus
    cancel_requested: bool
    process_signalled: bool

