"""Agent 状态、错误、工具结果和 Usage 的结构化领域模型。"""

from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from app.agent.core.events import AgentEvent
from app.agent.core.messages import AgentMessage


class AgentStatus(StrEnum):
    """Agent 任务生命周期状态。"""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AgentError(BaseModel):
    """可安全序列化的 Agent 错误，不保存异常对象和堆栈。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=2_000)
    retryable: bool = False
    details: dict[str, JsonValue] = Field(default_factory=dict)


class AgentUsage(BaseModel):
    """一个 Agent 任务内多次模型请求的累计 Token。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_total(self) -> "AgentUsage":
        if self.total_tokens != self.input_tokens + self.output_tokens:
            raise ValueError("total_tokens must equal input_tokens + output_tokens")
        return self

    def add(self, other: "AgentUsage") -> "AgentUsage":
        """返回累计后的新快照，不修改当前 Usage。"""

        return AgentUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
        )


class AgentToolResult(BaseModel):
    """Agent State 保存的标准化工具 Observation。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool_call_id: str = Field(min_length=1, max_length=256)
    tool_name: str = Field(min_length=1, max_length=64)
    success: bool
    data: JsonValue | None = None
    error: AgentError | None = None
    execution_time_ms: float = Field(default=0, ge=0)
    result_summary: str = Field(min_length=1, max_length=1_000)

    @model_validator(mode="after")
    def validate_outcome(self) -> "AgentToolResult":
        if self.success and self.error is not None:
            raise ValueError("successful tool result cannot contain error")
        if not self.success and self.error is None:
            raise ValueError("failed tool result must contain error")
        return self


class AgentState(BaseModel):
    """一次 Agent 任务的不可变执行快照。

    业务模块不得直接赋值或拼接字段。所有状态更新统一交给 AgentStateMachine，
    由状态机同时维护计数、时间、事件序号和合法状态流转。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: UUID
    user_id: str = Field(min_length=1, max_length=128)
    conversation_id: UUID | None = None
    original_input: str = Field(min_length=1, max_length=20_000)
    messages: tuple[AgentMessage, ...] = ()
    current_step: int = Field(default=0, ge=0)
    tool_call_count: int = Field(default=0, ge=0)
    execution_status: AgentStatus = AgentStatus.PENDING
    tool_results: tuple[AgentToolResult, ...] = ()
    execution_events: tuple[AgentEvent, ...] = ()
    aggregate_usage: AgentUsage = Field(default_factory=AgentUsage)
    final_answer: str | None = Field(default=None, max_length=200_000)
    error: AgentError | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("user_id", "original_input")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("state text cannot be blank")
        return normalized

    @field_validator("created_at", "updated_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("state timestamps must be timezone-aware")
        return value

    @model_validator(mode="after")
    def validate_terminal_payload(self) -> "AgentState":
        if self.updated_at < self.created_at:
            raise ValueError("updated_at cannot be before created_at")
        if self.tool_call_count < len(self.tool_results):
            raise ValueError("tool results cannot exceed started tool calls")
        if any(event.task_id != self.task_id for event in self.execution_events):
            raise ValueError("all execution events must belong to this task")
        expected_sequences = list(range(1, len(self.execution_events) + 1))
        if [event.sequence for event in self.execution_events] != expected_sequences:
            raise ValueError("execution event sequences must be consecutive")
        started_calls = sum(
            event.type.value == "tool_call_started" for event in self.execution_events
        )
        if started_calls != self.tool_call_count:
            raise ValueError("tool_call_count must equal started tool call events")
        if self.execution_status == AgentStatus.COMPLETED:
            if self.final_answer is None or not self.final_answer.strip():
                raise ValueError("completed state requires final_answer")
            if self.error is not None:
                raise ValueError("completed state cannot contain error")
        elif self.execution_status == AgentStatus.FAILED:
            if self.error is None:
                raise ValueError("failed state requires error")
            if self.final_answer is not None:
                raise ValueError("failed state cannot contain final_answer")
        elif self.final_answer is not None or self.error is not None:
            raise ValueError("non-terminal state cannot contain final_answer or error")
        return self
