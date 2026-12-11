"""Agent 执行完成后返回给上层的稳定结果。"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.agent.core.state import AgentError, AgentState, AgentStatus, AgentUsage


class AgentResult(BaseModel):
    """传输无关的 Agent 结果，只包含可公开的任务摘要。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: UUID
    user_id: str
    conversation_id: UUID | None
    status: AgentStatus
    final_answer: str | None = None
    error: AgentError | None = None
    current_step: int = Field(ge=0)
    tool_call_count: int = Field(ge=0)
    usage: AgentUsage
    event_count: int = Field(ge=0)
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def require_terminal_status(self) -> "AgentResult":
        if self.status not in {
            AgentStatus.COMPLETED,
            AgentStatus.FAILED,
            AgentStatus.CANCELLED,
        }:
            raise ValueError("AgentResult requires a terminal state")
        if self.status == AgentStatus.COMPLETED:
            if self.final_answer is None or not self.final_answer.strip():
                raise ValueError("completed result requires final_answer")
            if self.error is not None:
                raise ValueError("completed result cannot contain error")
        elif self.status == AgentStatus.FAILED:
            if self.error is None:
                raise ValueError("failed result requires error")
            if self.final_answer is not None:
                raise ValueError("failed result cannot contain final_answer")
        elif self.final_answer is not None or self.error is not None:
            raise ValueError("cancelled result cannot contain final_answer or error")
        return self

    @classmethod
    def from_state(cls, state: AgentState) -> "AgentResult":
        """从终态 State 构造结果，避免 API 或 Runtime 重复映射字段。"""

        return cls(
            task_id=state.task_id,
            user_id=state.user_id,
            conversation_id=state.conversation_id,
            status=state.execution_status,
            final_answer=state.final_answer,
            error=state.error,
            current_step=state.current_step,
            tool_call_count=state.tool_call_count,
            usage=state.aggregate_usage,
            event_count=len(state.execution_events),
            created_at=state.created_at,
            updated_at=state.updated_at,
        )
