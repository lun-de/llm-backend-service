"""明确区分用户会话上下文和一次 Agent 执行上下文。"""

from datetime import UTC, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from app.agent.core.config import AgentConfig
from app.agent.core.messages import AgentMessage
from app.security.context import SecurityContext


class AgentContext(BaseModel):
    """创建任务时的业务上下文。

    `conversation_history` 只是可选输入，不会被复制进 AgentState.execution_events，
    从结构上避免把长期会话历史和单次 Agent 执行状态混为一体。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    original_input: str = Field(min_length=1, max_length=20_000)
    conversation_id: UUID | None = None
    conversation_history: tuple[AgentMessage, ...] = ()
    allowed_tool_names: tuple[str, ...] = ()
    metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("user_id", "original_input")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("context text cannot be blank")
        return normalized

    @field_validator("allowed_tool_names")
    @classmethod
    def normalize_tools(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(name.strip() for name in value)
        if any(not name for name in normalized):
            raise ValueError("tool names cannot be blank")
        if len(set(normalized)) != len(normalized):
            raise ValueError("tool names must be unique")
        return normalized


class AgentExecutionContext(BaseModel):
    """一次实际执行使用的、可序列化的可信控制上下文。

    取消令牌、数据库 Session 等运行时对象不会塞入这个 Pydantic 快照；它们由
    Phase 10.3 的 ExecutionController 独立持有，防止状态序列化时泄漏内部对象。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: UUID
    user_id: str = Field(min_length=1, max_length=128)
    request_id: str = Field(min_length=1, max_length=128)
    config: AgentConfig = Field(default_factory=AgentConfig)
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    deadline_at: datetime
    # 仅存在于当前执行内，不进入 Agent State/Checkpoint 序列化。
    security_context: SecurityContext | None = Field(default=None, exclude=True)

    @field_validator("user_id", "request_id")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("execution context text cannot be blank")
        return normalized

    @field_validator("started_at", "deadline_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("execution timestamps must be timezone-aware")
        return value

    @model_validator(mode="after")
    def validate_deadline(self) -> "AgentExecutionContext":
        if self.deadline_at <= self.started_at:
            raise ValueError("deadline_at must be after started_at")
        return self
