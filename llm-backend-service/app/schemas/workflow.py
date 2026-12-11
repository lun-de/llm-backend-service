"""Workflow API 请求和公开响应契约。"""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class WorkflowCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workflow_type: str = Field(min_length=2, max_length=64)
    version: str | None = Field(default=None, max_length=32)
    input: dict[str, Any]
    config: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class WorkflowTaskView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    workflow_type: str
    workflow_version: str
    thread_id: str
    status: str
    current_node: str | None
    result_payload: dict[str, Any] | None
    error_code: str | None
    error_message: str | None
    retry_count: int
    row_version: int
    last_event_sequence: int
    created_at: datetime
    updated_at: datetime


class WorkflowExecutionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    attempt_number: int
    trigger_type: str
    status: str
    worker_id: str | None
    current_node: str | None
    retry_count: int
    error_code: str | None
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class WorkflowEventView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    workflow_id: UUID
    execution_id: UUID | None
    sequence: int
    event_type: str
    node_name: str | None
    request_id: str
    summary: str
    event_data: dict[str, Any]
    created_at: datetime


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)
    decision: str = Field(pattern="^(approve|reject)$")
    parameters: dict[str, Any] = Field(default_factory=dict)
    comment: str | None = Field(default=None, max_length=2000)


class WorkflowApprovalView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    workflow_id: UUID
    execution_id: UUID | None
    action_type: str
    status: str
    request_payload: dict[str, Any]
    decision_payload: dict[str, Any] | None
    decision_comment: str | None
    decided_by: str | None
    decided_at: datetime | None
    row_version: int
    created_at: datetime
