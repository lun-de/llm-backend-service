"""Agent 任务与执行事件持久化模型。"""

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


class AgentTask(TimestampMixin, Base):
    """任务查询摘要以及用于精确读取的安全 State 快照。"""

    __tablename__ = "agent_task"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_agent_task_status",
        ),
        CheckConstraint("current_step >= 0", name="ck_agent_task_current_step"),
        CheckConstraint("tool_call_count >= 0", name="ck_agent_task_tool_call_count"),
        Index(
            "ix_agent_task_user_updated",
            "tenant_id",
            "user_id",
            "updated_at",
            "id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        String(128), nullable=False, default="dev-tenant"
    )
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("conversation.id", ondelete="SET NULL"),
        nullable=True,
    )
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    current_step: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tool_call_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    final_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_retryable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Phase 10.10 不允许自动恢复；只有未来保存了幂等证明后才可显式开启。
    resume_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # 取消请求与最终 cancelled 状态分开：跨进程可以看到请求，但只有执行器完成
    # 清理后才能写入不可逆终态。
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    state_payload: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    events: Mapped[list["AgentExecutionEvent"]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="AgentExecutionEvent.sequence",
    )


class AgentExecutionEvent(Base):
    """按任务内 sequence 排序的安全执行事件。"""

    __tablename__ = "agent_execution_event"
    __table_args__ = (
        UniqueConstraint("task_id", "sequence", name="uq_agent_event_task_sequence"),
        CheckConstraint("sequence >= 1", name="ck_agent_event_sequence"),
        CheckConstraint("step_number >= 0", name="ck_agent_event_step_number"),
        Index("ix_agent_event_task_sequence", "task_id", "sequence"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("agent_task.id", ondelete="CASCADE"),
        nullable=False,
    )
    request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    step_number: Mapped[int] = mapped_column(Integer, nullable=False)
    tool_call_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    tool_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    summary: Mapped[str] = mapped_column(String(1_000), nullable=False)
    event_data: Mapped[dict[str, Any]] = mapped_column(_JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )

    task: Mapped[AgentTask] = relationship(back_populates="events")
