"""Workflow State、Reducer 和运行时上下文。"""

from app.workflow.core.context import WorkflowRuntimeContext
from app.workflow.core.reducers import (
    append_unique_strings,
    merge_branch_results,
    merge_node_results,
)
from app.workflow.core.state import BaseWorkflowState, WorkflowErrorEntry

__all__ = [
    "BaseWorkflowState",
    "WorkflowErrorEntry",
    "WorkflowRuntimeContext",
    "append_unique_strings",
    "merge_branch_results",
    "merge_node_results",
]
