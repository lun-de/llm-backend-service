"""Workflow 业务状态机；数据库更新前统一验证迁移。"""

from app.workflow.core.enums import TERMINAL_WORKFLOW_STATUSES, WorkflowStatus

_ALLOWED: dict[WorkflowStatus, frozenset[WorkflowStatus]] = {
    WorkflowStatus.QUEUED: frozenset(
        {WorkflowStatus.RUNNING, WorkflowStatus.CANCELLED}
    ),
    WorkflowStatus.RUNNING: frozenset(
        {
            WorkflowStatus.COMPLETED,
            WorkflowStatus.FAILED,
            WorkflowStatus.RETRY_SCHEDULED,
            WorkflowStatus.AWAITING_APPROVAL,
            WorkflowStatus.PAUSED,
            WorkflowStatus.CANCELLING,
            WorkflowStatus.MANUAL_REVIEW,
        }
    ),
    WorkflowStatus.RETRY_SCHEDULED: frozenset(
        {WorkflowStatus.RUNNING, WorkflowStatus.CANCELLED}
    ),
    WorkflowStatus.AWAITING_APPROVAL: frozenset(
        {WorkflowStatus.RESUMING, WorkflowStatus.CANCELLED}
    ),
    WorkflowStatus.PAUSED: frozenset(
        {WorkflowStatus.RESUMING, WorkflowStatus.CANCELLED}
    ),
    WorkflowStatus.RESUMING: frozenset(
        {WorkflowStatus.RUNNING, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED}
    ),
    WorkflowStatus.CANCELLING: frozenset({WorkflowStatus.CANCELLED}),
    WorkflowStatus.MANUAL_REVIEW: frozenset(
        {WorkflowStatus.RESUMING, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED}
    ),
    WorkflowStatus.COMPLETED: frozenset(),
    WorkflowStatus.FAILED: frozenset(),
    WorkflowStatus.CANCELLED: frozenset(),
}


class InvalidWorkflowTransition(ValueError):
    pass


def require_workflow_transition(
    current: WorkflowStatus | str, target: WorkflowStatus | str
) -> tuple[WorkflowStatus, WorkflowStatus]:
    """校验状态迁移；同状态视为幂等，不允许终态反转。"""

    source = WorkflowStatus(current)
    destination = WorkflowStatus(target)
    if source == destination:
        return source, destination
    if source in TERMINAL_WORKFLOW_STATUSES or destination not in _ALLOWED[source]:
        raise InvalidWorkflowTransition(
            f"invalid workflow transition: {source.value} -> {destination.value}"
        )
    return source, destination
