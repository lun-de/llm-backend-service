"""Multi-Agent Collaboration、委派、执行、消息与冲突 ORM 模型。"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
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


class MultiAgentCollaboration(TimestampMixin, Base):
    """一次用户可见的多 Agent 协作业务根对象。"""

    __tablename__ = "multi_agent_collaboration"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','awaiting_approval','completed','failed',"
            "'cancelling','cancelled')",
            name="ck_multi_agent_collaboration_status",
        ),
        CheckConstraint("row_version >= 1", name="ck_multi_agent_collaboration_version"),
        CheckConstraint("execution_count >= 0", name="ck_multi_agent_execution_count"),
        CheckConstraint("llm_call_count >= 0", name="ck_multi_agent_llm_calls"),
        CheckConstraint("total_tokens >= 0", name="ck_multi_agent_total_tokens"),
        UniqueConstraint(
            "tenant_id", "user_id", "client_idempotency_key", name="uq_multi_agent_user_idempotency"
        ),
        Index("ix_multi_agent_collaboration_user_created", "tenant_id", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("workflow_task.id", ondelete="SET NULL"), unique=True
    )
    tenant_id: Mapped[str] = mapped_column(String(128), nullable=False, default="dev-tenant")
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    security_snapshot: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    input_payload: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False, default=dict)
    policy_snapshot: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False, default=dict)
    agent_snapshots: Mapped[list[dict[str, Any]]] = mapped_column(
        _JSON, nullable=False, default=list
    )
    result_payload: Mapped[dict[str, Any] | None] = mapped_column(_JSON)
    error_code: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)
    execution_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    llm_call_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_cost: Mapped[Decimal] = mapped_column(
        Numeric(18, 8), nullable=False, default=Decimal("0")
    )
    current_round: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_message_sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    client_idempotency_key: Mapped[str | None] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), onupdate=func.now()
    )

    tasks: Mapped[list["MultiAgentTask"]] = relationship(
        back_populates="collaboration", cascade="all, delete-orphan", passive_deletes=True
    )
    messages: Mapped[list["MultiAgentMessage"]] = relationship(
        back_populates="collaboration", cascade="all, delete-orphan", passive_deletes=True
    )


class MultiAgentTask(TimestampMixin, Base):
    """Supervisor 创建的结构化委派任务，不等同于已有 AgentTask。"""

    __tablename__ = "multi_agent_task"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','assigned','running','completed','failed','cancelled','timeout')",
            name="ck_multi_agent_task_status",
        ),
        CheckConstraint("depth >= 0", name="ck_multi_agent_task_depth"),
        CheckConstraint("round_no >= 0", name="ck_multi_agent_task_round"),
        UniqueConstraint(
            "collaboration_id", "task_key", name="uq_multi_agent_task_key"
        ),
        UniqueConstraint(
            "collaboration_id", "idempotency_key", name="uq_multi_agent_task_idempotency"
        ),
        Index(
            "ix_multi_agent_task_dispatch",
            "collaboration_id",
            "status",
            "priority",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    collaboration_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("multi_agent_collaboration.id", ondelete="CASCADE"), nullable=False
    )
    parent_task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("multi_agent_task.id", ondelete="SET NULL")
    )
    task_key: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    objective: Mapped[str] = mapped_column(Text, nullable=False)
    capability: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    assigned_agent_id: Mapped[str | None] = mapped_column(String(128))
    assigned_agent_version: Mapped[str | None] = mapped_column(String(32))
    input_schema: Mapped[str] = mapped_column(String(128), nullable=False)
    output_schema: Mapped[str] = mapped_column(String(128), nullable=False)
    input_payload: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False)
    output_payload: Mapped[dict[str, Any] | None] = mapped_column(_JSON)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    round_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    timeout_seconds: Mapped[float] = mapped_column(nullable=False, default=300.0)
    error_code: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    collaboration: Mapped[MultiAgentCollaboration] = relationship(back_populates="tasks")
    executions: Mapped[list["MultiAgentExecution"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", passive_deletes=True
    )


class MultiAgentTaskDependency(Base):
    """委派任务 DAG 的一条有向边。"""

    __tablename__ = "multi_agent_task_dependency"
    __table_args__ = (
        CheckConstraint("task_id <> depends_on_task_id", name="ck_multi_agent_no_self_dependency"),
    )

    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("multi_agent_task.id", ondelete="CASCADE"), primary_key=True
    )
    depends_on_task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("multi_agent_task.id", ondelete="CASCADE"), primary_key=True
    )


class MultiAgentExecution(TimestampMixin, Base):
    """一个 Delegation Task 的一次实际 Agent 执行尝试。"""

    __tablename__ = "multi_agent_execution"
    __table_args__ = (
        CheckConstraint("attempt >= 1", name="ck_multi_agent_execution_attempt"),
        CheckConstraint(
            "status IN ('pending','running','completed','failed','cancelled','timeout')",
            name="ck_multi_agent_execution_status",
        ),
        UniqueConstraint("task_id", "attempt", name="uq_multi_agent_execution_attempt"),
        Index("ix_multi_agent_execution_task_created", "task_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("multi_agent_task.id", ondelete="CASCADE"), nullable=False
    )
    agent_task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("agent_task.id", ondelete="SET NULL")
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    agent_id: Mapped[str] = mapped_column(String(128), nullable=False)
    agent_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    llm_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_cost: Mapped[Decimal] = mapped_column(
        Numeric(18, 8), nullable=False, default=Decimal("0")
    )
    result_summary: Mapped[str | None] = mapped_column(String(2000))
    error_code: Mapped[str | None] = mapped_column(String(128))
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)

    task: Mapped[MultiAgentTask] = relationship(back_populates="executions")


class MultiAgentMessage(Base):
    """Agent 间追加式协议消息，不复用用户 Conversation Message。"""

    __tablename__ = "multi_agent_message"
    __table_args__ = (
        UniqueConstraint(
            "collaboration_id", "sequence", name="uq_multi_agent_message_sequence"
        ),
        Index("ix_multi_agent_message_task_created", "task_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    collaboration_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("multi_agent_collaboration.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("multi_agent_task.id", ondelete="CASCADE")
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    source_agent: Mapped[str] = mapped_column(String(128), nullable=False)
    target_agent: Mapped[str] = mapped_column(String(128), nullable=False)
    message_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_schema: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    causation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("multi_agent_message.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    collaboration: Mapped[MultiAgentCollaboration] = relationship(back_populates="messages")


class MultiAgentConflict(TimestampMixin, Base):
    """不能通过最后写入覆盖的结果冲突记录。"""

    __tablename__ = "multi_agent_conflict"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open','resolved','human_required')",
            name="ck_multi_agent_conflict_status",
        ),
        Index("ix_multi_agent_conflict_collaboration_status", "collaboration_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    collaboration_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("multi_agent_collaboration.id", ondelete="CASCADE"), nullable=False
    )
    conflict_type: Mapped[str] = mapped_column(String(64), nullable=False)
    field_path: Mapped[str] = mapped_column(String(512), nullable=False)
    candidate_payloads: Mapped[list[dict[str, Any]]] = mapped_column(_JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")
    resolution_payload: Mapped[dict[str, Any] | None] = mapped_column(_JSON)
    resolution_rule: Mapped[str | None] = mapped_column(String(128))
    reviewed_by: Mapped[str | None] = mapped_column(String(128))
