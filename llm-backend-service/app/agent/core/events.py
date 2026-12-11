"""Agent 执行事件；只记录公开摘要，不记录模型隐藏推理。"""

from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator


class AgentEventType(StrEnum):
    AGENT_STARTED = "agent_started"
    AGENT_THINKING = "agent_thinking"
    AGENT_STEP_STARTED = "agent_step_started"
    TOOL_CALL_STARTED = "tool_call_started"
    TOOL_CALL_COMPLETED = "tool_call_completed"
    TOOL_CALL_FAILED = "tool_call_failed"
    AGENT_STEP_COMPLETED = "agent_step_completed"
    PLAN_CREATED = "plan_created"
    PLAN_STEP_COMPLETED = "plan_step_completed"
    AGENT_COMPLETED = "agent_completed"
    AGENT_FAILED = "agent_failed"
    AGENT_CANCELLED = "agent_cancelled"


_PRIVATE_REASONING_KEYS = frozenset(
    {"thought", "thoughts", "reasoning", "chain_of_thought", "chain-of-thought"}
)


def _contains_private_reasoning(value: JsonValue) -> bool:
    """递归检查嵌套 JSON，避免把隐藏推理藏在子对象中绕过校验。"""

    if isinstance(value, dict):
        if {key.lower() for key in value} & _PRIVATE_REASONING_KEYS:
            return True
        return any(_contains_private_reasoning(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_private_reasoning(item) for item in value)
    return False


class AgentEvent(BaseModel):
    """可持久化、可通过 SSE 发送的安全事件。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: UUID = Field(default_factory=uuid4)
    task_id: UUID
    request_id: str = Field(min_length=1, max_length=128)
    type: AgentEventType
    sequence: int = Field(ge=1)
    step_number: int = Field(ge=0)
    summary: str = Field(min_length=1, max_length=1_000)
    tool_call_id: str | None = Field(default=None, min_length=1, max_length=256)
    tool_name: str | None = Field(default=None, min_length=1, max_length=64)
    data: dict[str, JsonValue] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("request_id", "summary")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("event text cannot be blank")
        return normalized

    @field_validator("data")
    @classmethod
    def reject_private_reasoning(cls, value: dict[str, JsonValue]) -> dict[str, JsonValue]:
        """从领域入口阻止常见隐藏推理字段进入事件和未来 SSE。"""

        if _contains_private_reasoning(value):
            raise ValueError("event data must not contain private model reasoning")
        return value

    @field_validator("created_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at must be timezone-aware")
        return value
