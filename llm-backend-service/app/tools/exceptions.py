"""工具注册和执行阶段的标准化异常。"""


class ToolError(Exception):
    """可安全返回给模型的工具异常基类。"""

    code = "TOOL_ERROR"


class ToolAlreadyRegisteredError(ToolError):
    code = "TOOL_ALREADY_REGISTERED"


class ToolDefinitionError(ToolError, ValueError):
    """工具定义本身不合法；同时继承 ValueError 保持旧调用方兼容。"""

    code = "TOOL_DEFINITION_INVALID"


class ToolNotFoundError(ToolError):
    code = "TOOL_NOT_FOUND"


class ToolValidationError(ToolError):
    code = "TOOL_VALIDATION_ERROR"


class ToolPermissionError(ToolError):
    code = "TOOL_PERMISSION_DENIED"


class ToolApprovalRequiredError(ToolError):
    code = "TOOL_APPROVAL_REQUIRED"


class ToolSecurityError(ToolError):
    code = "TOOL_SECURITY_BLOCKED"


class ToolTimeoutError(ToolError):
    code = "TOOL_TIMEOUT"


class ToolExecutionError(ToolError):
    code = "TOOL_EXECUTION_ERROR"


class ToolExternalServiceError(ToolError):
    """外部依赖已明确失败；默认不让 Agent 自动重复副作用操作。"""

    code = "TOOL_EXTERNAL_SERVICE_ERROR"


class ToolResultTooLargeError(ToolError):
    code = "TOOL_RESULT_TOO_LARGE"


class ToolCallLimitError(ToolError):
    code = "TOOL_CALL_LIMIT_EXCEEDED"
