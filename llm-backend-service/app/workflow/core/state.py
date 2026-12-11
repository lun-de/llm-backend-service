"""可持久化、可扩展且适合并行合并的 Workflow State。"""

from typing import Annotated, Any

from typing_extensions import TypedDict

from app.workflow.core.reducers import (
    append_unique_strings,
    merge_branch_results,
    merge_node_results,
)


class WorkflowErrorEntry(TypedDict):
    """进入 State 的安全错误摘要，不包含堆栈或秘密。"""

    code: str
    message: str
    retryable: bool
    node_name: str | None


class BaseWorkflowState(TypedDict, total=False):
    """所有 Graph 共用的最小状态；业务图应继承并增加自己的字段。

    State 中只允许 JSON 可序列化数据。Service、Session、Client、锁和协程必须放在
    `WorkflowRuntimeContext`，不能进入 Checkpoint。
    """

    workflow_id: str
    execution_id: str
    workflow_type: str
    workflow_version: str
    phase: str
    route: str
    stop_requested: bool
    terminal_reason: str | None
    input_payload: dict[str, Any]
    node_results: Annotated[dict[str, Any], merge_node_results]
    branch_results: Annotated[dict[str, Any], merge_branch_results]
    completed_nodes: Annotated[list[str], append_unique_strings]
    warnings: Annotated[list[str], append_unique_strings]
    errors: list[WorkflowErrorEntry]
    result: dict[str, Any]
    report_ref: str | None
