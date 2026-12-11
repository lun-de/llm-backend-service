"""Multi-Agent Collaboration 与 Delegation Task 状态机。"""

from app.multi_agent.core.enums import CollaborationStatus, DelegationTaskStatus

_COLLABORATION_TRANSITIONS = {
    CollaborationStatus.QUEUED: {CollaborationStatus.RUNNING, CollaborationStatus.CANCELLED},
    CollaborationStatus.RUNNING: {
        CollaborationStatus.AWAITING_APPROVAL,
        CollaborationStatus.COMPLETED,
        CollaborationStatus.FAILED,
        CollaborationStatus.CANCELLING,
    },
    CollaborationStatus.AWAITING_APPROVAL: {
        CollaborationStatus.RUNNING,
        CollaborationStatus.CANCELLED,
    },
    CollaborationStatus.CANCELLING: {CollaborationStatus.CANCELLED},
    CollaborationStatus.COMPLETED: set(),
    CollaborationStatus.FAILED: set(),
    CollaborationStatus.CANCELLED: set(),
}

_TASK_TRANSITIONS = {
    DelegationTaskStatus.PENDING: {
        DelegationTaskStatus.ASSIGNED,
        DelegationTaskStatus.CANCELLED,
    },
    DelegationTaskStatus.ASSIGNED: {
        DelegationTaskStatus.RUNNING,
        DelegationTaskStatus.CANCELLED,
    },
    DelegationTaskStatus.RUNNING: {
        DelegationTaskStatus.COMPLETED,
        DelegationTaskStatus.FAILED,
        DelegationTaskStatus.CANCELLED,
        DelegationTaskStatus.TIMEOUT,
    },
    DelegationTaskStatus.COMPLETED: set(),
    DelegationTaskStatus.FAILED: {DelegationTaskStatus.ASSIGNED},
    DelegationTaskStatus.CANCELLED: set(),
    DelegationTaskStatus.TIMEOUT: {DelegationTaskStatus.ASSIGNED},
}


class InvalidMultiAgentTransition(ValueError):
    pass


def require_collaboration_transition(current: str, target: CollaborationStatus) -> None:
    source = CollaborationStatus(current)
    if source != target and target not in _COLLABORATION_TRANSITIONS[source]:
        raise InvalidMultiAgentTransition(
            f"invalid collaboration transition: {source.value} -> {target.value}"
        )


def require_task_transition(current: str, target: DelegationTaskStatus) -> None:
    source = DelegationTaskStatus(current)
    if source != target and target not in _TASK_TRANSITIONS[source]:
        raise InvalidMultiAgentTransition(
            f"invalid delegation task transition: {source.value} -> {target.value}"
        )

