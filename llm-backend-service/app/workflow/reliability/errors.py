"""Workflow 错误分类，决定是否重试或转人工处理。"""

import asyncio
from enum import StrEnum


class WorkflowErrorCategory(StrEnum):
    TRANSIENT = "transient"
    EXTERNAL_SERVICE = "external_service"
    BUSINESS_VALIDATION = "business_validation"
    PERMANENT = "permanent"
    UNKNOWN = "unknown"


class WorkflowExecutionError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        code: str,
        category: WorkflowErrorCategory,
        retryable: bool,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.category = category
        self.retryable = retryable


def classify_workflow_error(exc: Exception) -> WorkflowExecutionError:
    """将原始异常转换为安全、可持久化的错误事实。"""

    if isinstance(exc, WorkflowExecutionError):
        return exc
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, ConnectionError)):
        return WorkflowExecutionError(
            "外部依赖暂时不可用",
            code="WORKFLOW_TRANSIENT_FAILURE",
            category=WorkflowErrorCategory.TRANSIENT,
            retryable=True,
        )
    if isinstance(exc, (ValueError, TypeError)):
        return WorkflowExecutionError(
            str(exc),
            code="WORKFLOW_INPUT_INVALID",
            category=WorkflowErrorCategory.BUSINESS_VALIDATION,
            retryable=False,
        )
    return WorkflowExecutionError(
        "Workflow 节点执行失败",
        code="WORKFLOW_NODE_FAILED",
        category=WorkflowErrorCategory.UNKNOWN,
        retryable=False,
    )
