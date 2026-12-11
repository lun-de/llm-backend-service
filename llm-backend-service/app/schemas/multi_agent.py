"""Multi-Agent HTTP 请求与公开响应契约。"""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.multi_agent.core import CollaborationPolicy


class MultiAgentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str = Field(min_length=1, max_length=20_000)
    input: dict[str, Any] = Field(default_factory=dict)
    policy: CollaborationPolicy = Field(default_factory=CollaborationPolicy)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("goal")
    @classmethod
    def normalize_goal(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("goal cannot be blank")
        return normalized


class MultiAgentCollaborationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workflow_id: UUID | None
    status: str
    goal: str
    policy_snapshot: dict[str, Any]
    result_payload: dict[str, Any] | None
    error_code: str | None
    error_message: str | None
    execution_count: int
    llm_call_count: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    estimated_cost: Decimal
    current_round: int
    row_version: int
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class MultiAgentTaskView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parent_task_id: UUID | None
    task_key: str
    title: str
    objective: str
    capability: str
    status: str
    assigned_agent_id: str | None
    assigned_agent_version: str | None
    input_schema: str
    output_schema: str
    output_payload: dict[str, Any] | None
    depth: int
    round_no: int
    error_code: str | None
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class MultiAgentExecutionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_id: UUID
    attempt: int
    agent_id: str
    agent_version: str
    status: str
    model: str | None
    llm_calls: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    estimated_cost: Decimal
    result_summary: str | None
    error_code: str | None
    error_message: str | None
    duration_ms: int | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class MultiAgentMessageView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_id: UUID | None
    sequence: int
    source_agent: str
    target_agent: str
    message_type: str
    payload_schema: str
    payload: dict[str, Any]
    correlation_id: str
    causation_id: UUID | None
    created_at: datetime

