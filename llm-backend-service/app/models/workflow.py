"""Workflow 业务任务、执行、节点尝试和公开事件模型。"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utc_now

_JSON = JSON().with_variant(JSONB, "postgresql")


class WorkflowTask(TimestampMixin, Base):
    """用户可查询的 Workflow 业务事实，不等同于 LangGraph Checkpoint。"""

    __tablename__ = "workflow_task"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','paused','awaiting_approval',"
            "'retry_scheduled','resuming','completed','failed','cancelling',"
            "'cancelled','manual_review')",
            name="ck_workflow_task_status",
        ),
        CheckConstraint("retry_count >= 0", name="ck_workflow_task_retry_count"),
        CheckConstraint("row_version >= 1", name="ck_workflow_task_row_version"),
        CheckConstraint(
            "last_event_sequence >= 0", name="ck_workflow_task_event_sequence"
        ),
        UniqueConstraint(
            "tenant_id", "user_id",
            "client_idempotency_key",
            name="uq_workflow_task_user_idempotency",
        ),
        Index("ix_workflow_task_user_updated", "tenant_id", "user_id", "updated_at", "id"),
        Index(
            "ix_workflow_task_dispatch",
            "status",
            "next_run_at",
            "lease_expires_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False, default="dev-tenant")
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    workflow_type: Mapped[str] = mapped_column(String(64), nullable=False)
    workflow_version: Mapped[str] = mapped_column(String(32), nullable=False)
    thread_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    input_payload: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False)
    config_snapshot: Mapped[dict[str, Any]] = mapped_column(
        _JSON, nullable=False, default=dict
    )
    result_payload: Mapped[dict[str, Any] | None] = mapped_column(_JSON, nullable=True)
    current_node: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_event_sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    client_idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True
    )
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pause_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    executions: Mapped[list["WorkflowExecution"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", passive_deletes=True
    )
    events: Mapped[list["WorkflowEvent"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", passive_deletes=True
    )
    approvals: Mapped[list["WorkflowApproval"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", passive_deletes=True
    )


class WorkflowExecution(TimestampMixin, Base):
    """一次 start/resume/retry/recovery 执行尝试。"""

    __tablename__ = "workflow_execution"
    __table_args__ = (
        UniqueConstraint(
            "workflow_id", "attempt_number", name="uq_workflow_execution_attempt"
        ),
        CheckConstraint("attempt_number >= 1", name="ck_workflow_execution_attempt"),
        CheckConstraint("retry_count >= 0", name="ck_workflow_execution_retry"),
        CheckConstraint(
            "trigger_type IN ('start','resume','retry','recovery')",
            name="ck_workflow_execution_trigger",
        ),
        CheckConstraint(
            "status IN ('pending','running','interrupted','completed','failed','cancelled')",
            name="ck_workflow_execution_status",
        ),
        Index("ix_workflow_execution_task_created", "workflow_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workflow_task.id", ondelete="CASCADE"), nullable=False
    )
    parent_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("workflow_execution.id", ondelete="SET NULL"), nullable=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    start_checkpoint_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    end_checkpoint_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    current_node: Mapped[str | None] = mapped_column(String(128), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    task: Mapped[WorkflowTask] = relationship(back_populates="executions")
    node_executions: Mapped[list["WorkflowNodeExecution"]] = relationship(
        back_populates="execution", cascade="all, delete-orphan", passive_deletes=True
    )


class WorkflowNodeExecution(TimestampMixin, Base):
    """Node 尝试及外部副作用幂等记录。"""

    __tablename__ = "workflow_node_execution"
    __table_args__ = (
        CheckConstraint("attempt_number >= 1", name="ck_workflow_node_attempt"),
        CheckConstraint(
            "status IN ('running','completed','failed','skipped','unknown')",
            name="ck_workflow_node_status",
        ),
        Index(
            "ix_workflow_node_execution_lookup",
            "workflow_id",
            "node_name",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workflow_task.id", ondelete="CASCADE"), nullable=False
    )
    execution_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workflow_execution.id", ondelete="CASCADE"), nullable=False
    )
    node_name: Mapped[str] = mapped_column(String(128), nullable=False)
    branch_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="running")
    idempotency_key: Mapped[str | None] = mapped_column(
        String(255), nullable=True, unique=True
    )
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    result_summary: Mapped[str | None] = mapped_column(String(2_000), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    execution: Mapped[WorkflowExecution] = relationship(back_populates="node_executions")


class WorkflowEvent(Base):
    """供历史查询和 SSE 补偿的安全追加式事件。"""

    __tablename__ = "workflow_event"
    __table_args__ = (
        UniqueConstraint("workflow_id", "sequence", name="uq_workflow_event_sequence"),
        CheckConstraint("sequence >= 1", name="ck_workflow_event_sequence"),
        Index("ix_workflow_event_task_sequence", "workflow_id", "sequence"),
        Index("ix_workflow_event_execution_created", "execution_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workflow_task.id", ondelete="CASCADE"), nullable=False
    )
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("workflow_execution.id", ondelete="SET NULL"), nullable=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    node_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    node_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("workflow_node_execution.id", ondelete="SET NULL"), nullable=True
    )
    parent_execution_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    summary: Mapped[str] = mapped_column(String(1_000), nullable=False)
    event_data: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    task: Mapped[WorkflowTask] = relationship(back_populates="events")


class WorkflowApproval(TimestampMixin, Base):
    """一次不可重复决策的人工审批请求及审计记录。"""

    __tablename__ = "workflow_approval"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','approved','rejected','cancelled')",
            name="ck_workflow_approval_status",
        ),
        CheckConstraint("row_version >= 1", name="ck_workflow_approval_version"),
        Index("ix_workflow_approval_task_status", "workflow_id", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("workflow_task.id", ondelete="CASCADE"), nullable=False
    )
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("workflow_execution.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False, default="dev-tenant")
    requester_id: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    request_payload: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False)
    decision_payload: Mapped[dict[str, Any] | None] = mapped_column(_JSON, nullable=True)
    decision_comment: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    operation_digest: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    required_permission: Mapped[str | None] = mapped_column(String(160), nullable=True)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="medium")
    allow_self_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    task: Mapped[WorkflowTask] = relationship(back_populates="approvals")
