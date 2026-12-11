"""与 LangGraph 兼容的共享状态、局部上下文和确定性 Reducer。"""

from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID
from app.security.context import SecurityContext

from typing_extensions import TypedDict


class TaskResultRef(TypedDict):
    task_id: str
    status: str
    output_ref: str | None


def merge_task_result_refs(
    current: list[TaskResultRef], updates: list[TaskResultRef]
) -> list[TaskResultRef]:
    """按 task_id 幂等合并；同任务不一致结果必须进入 Conflict 而非覆盖。"""

    merged = {item["task_id"]: item for item in current}
    for item in updates:
        existing = merged.get(item["task_id"])
        if existing is not None and existing != item:
            raise ValueError(f"conflicting task state update: {item['task_id']}")
        merged[item["task_id"]] = item
    return [merged[key] for key in sorted(merged)]


class MultiAgentState(TypedDict, total=False):
    workflow_id: str
    execution_id: str
    workflow_type: str
    workflow_version: str
    input_payload: dict[str, Any]
    collaboration_id: str
    goal: str
    task_ids: list[str]
    completed_tasks: Annotated[list[TaskResultRef], merge_task_result_refs]
    aggregate_result: dict[str, Any]
    review: dict[str, Any]
    result: dict[str, Any]


@dataclass(frozen=True, slots=True)
class AgentLocalContext:
    """单个 Worker 的最小私有上下文，不包含完整 Conversation 或其他 Agent 私有状态。"""

    collaboration_id: UUID
    task_id: UUID
    user_id: str
    objective: str
    input_payload: dict[str, Any]
    dependency_results: tuple[dict[str, Any], ...]
    allowed_tools: tuple[str, ...]
    security_context: SecurityContext | None = None
