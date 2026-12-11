"""Workflow 业务持久化状态枚举。"""

from enum import StrEnum


class WorkflowStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    AWAITING_APPROVAL = "awaiting_approval"
    RETRY_SCHEDULED = "retry_scheduled"
    RESUMING = "resuming"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    MANUAL_REVIEW = "manual_review"


class WorkflowExecutionStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    INTERRUPTED = "interrupted"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WorkflowExecutionTrigger(StrEnum):
    START = "start"
    RESUME = "resume"
    RETRY = "retry"
    RECOVERY = "recovery"


class WorkflowNodeStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    UNKNOWN = "unknown"


class WorkflowApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class WorkflowEventType(StrEnum):
    WORKFLOW_QUEUED = "workflow_queued"
    WORKFLOW_STARTED = "workflow_started"
    NODE_STARTED = "node_started"
    NODE_COMPLETED = "node_completed"
    NODE_FAILED = "node_failed"
    NODE_RETRY_SCHEDULED = "node_retry_scheduled"
    WORKFLOW_INTERRUPTED = "workflow_interrupted"
    APPROVAL_REQUIRED = "approval_required"
    WORKFLOW_RESUMED = "workflow_resumed"
    WORKFLOW_PAUSE_REQUESTED = "workflow_pause_requested"
    WORKFLOW_PAUSED = "workflow_paused"
    WORKFLOW_CANCEL_REQUESTED = "workflow_cancel_requested"
    WORKFLOW_COMPLETED = "workflow_completed"
    WORKFLOW_FAILED = "workflow_failed"
    WORKFLOW_CANCELLED = "workflow_cancelled"
    WORKFLOW_RECOVERY_STARTED = "workflow_recovery_started"
    WORKFLOW_RECOVERY_COMPLETED = "workflow_recovery_completed"
    MULTI_AGENT_PLAN_CREATED = "multi_agent_plan_created"
    MULTI_AGENT_TASK_STARTED = "multi_agent_task_started"
    MULTI_AGENT_TASK_COMPLETED = "multi_agent_task_completed"
    MULTI_AGENT_TASK_FAILED = "multi_agent_task_failed"
    MULTI_AGENT_AGGREGATED = "multi_agent_aggregated"
    MULTI_AGENT_REVIEWED = "multi_agent_reviewed"


TERMINAL_WORKFLOW_STATUSES = frozenset(
    {WorkflowStatus.COMPLETED, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED}
)
