"""Multi-Agent 持久化状态与协议枚举。"""

from enum import StrEnum


class CollaborationStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"


class DelegationTaskStatus(StrEnum):
    PENDING = "pending"
    ASSIGNED = "assigned"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"


class AgentExecutionStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"


class AgentMessageType(StrEnum):
    TASK_ASSIGNED = "task.assigned"
    TASK_PROGRESS = "task.progress"
    TASK_RESULT = "task.result"
    TASK_FAILED = "task.failed"
    CLARIFICATION_REQUESTED = "clarification.requested"
    EVIDENCE_SHARED = "evidence.shared"
    CONFLICT_DETECTED = "conflict.detected"
    REVIEW_DECISION = "review.decision"


class ConflictStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    HUMAN_REQUIRED = "human_required"


TERMINAL_TASK_STATUSES = frozenset(
    {
        DelegationTaskStatus.COMPLETED,
        DelegationTaskStatus.FAILED,
        DelegationTaskStatus.CANCELLED,
        DelegationTaskStatus.TIMEOUT,
    }
)

