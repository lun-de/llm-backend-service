"""工具定义、权限上下文、执行上下文和执行结果的稳定领域类型。"""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol, TypeAlias
from uuid import UUID

from pydantic import BaseModel

ToolHandler: TypeAlias = Callable[[BaseModel, "ToolContext"], Awaitable[Any] | Any]


class ToolSideEffect(StrEnum):
    """工具副作用等级；执行器据此采用保守的并发策略。"""

    READ_ONLY = "read_only"
    IDEMPOTENT_WRITE = "idempotent_write"
    NON_IDEMPOTENT_WRITE = "non_idempotent_write"


@dataclass(frozen=True, slots=True)
class ToolPermissionContext:
    """Registry 用于筛选模型可见工具的可信用户上下文。"""

    user_id: str
    conversation_id: UUID | None = None
    task_id: UUID | None = None
    roles: frozenset[str] = frozenset()


class ToolPermissionPolicy(Protocol):
    """动态工具权限策略；实现必须是无副作用的同步判断。"""

    def is_allowed(self, context: ToolPermissionContext) -> bool: ...


@dataclass(frozen=True, slots=True)
class ToolExecutionContext:
    """由后端创建的可信执行上下文，任何字段都不能由模型参数覆盖。"""

    user_id: str
    # Agent 任务可以是无会话任务；现有 Chat Tool 仍会传入真实 conversation_id。
    conversation_id: UUID | None = None
    task_id: UUID | None = None
    request_id: str | None = None
    # 原始用户输入只用于工具边界的确定性校验（例如“今天”日期兜底），
    # 不会作为模型可写参数或敏感执行状态持久化。
    original_input: str | None = None
    current_step: int | None = None
    roles: frozenset[str] = frozenset()
    # 由认证边界或后台 Worker 重建；模型参数无法覆盖。
    security_context: Any | None = None
    cancellation_token: Any | None = None


# Phase 5 公开过 ToolContext，保留别名避免业务工具和调用方迁移。
ToolContext = ToolExecutionContext


@dataclass(frozen=True, slots=True)
class ToolExecutionPolicy:
    """执行器全局安全策略；单工具只能在受控范围内收紧或覆盖。"""

    timeout_seconds: float = 5.0
    max_concurrency: int = 4
    max_batch_calls: int = 100
    max_result_bytes: int = 256 * 1024
    sensitive_fields: frozenset[str] = frozenset(
        {
            "authorization",
            "cookie",
            "api_key",
            "openai_api_key",
            "password",
            "secret",
            "token",
        }
    )

    def __post_init__(self) -> None:
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be greater than zero")
        if self.max_concurrency < 1:
            raise ValueError("max_concurrency must be at least one")
        if self.max_batch_calls < 1:
            raise ValueError("max_batch_calls must be at least one")
        if self.max_result_bytes < 1:
            raise ValueError("max_result_bytes must be at least one")
        if not isinstance(self.sensitive_fields, frozenset) or any(
            not isinstance(field, str) or not field.strip()
            for field in self.sensitive_fields
        ):
            raise ValueError("sensitive_fields must contain non-blank strings")


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """一个后端可执行工具及其输入模型、权限和处理函数。"""

    name: str
    description: str
    arguments_model: type[BaseModel]
    handler: ToolHandler
    allowed_user_ids: frozenset[str] | None = None
    permission_policy: ToolPermissionPolicy | None = None
    enabled: bool = True
    version: str = "1.0"
    tags: frozenset[str] = frozenset()
    side_effect: ToolSideEffect = ToolSideEffect.READ_ONLY
    concurrency_safe: bool = False
    timeout_seconds: float | None = None
    max_result_bytes: int | None = None
    sensitive_fields: frozenset[str] = frozenset()
    required_permissions: frozenset[str] = frozenset()
    risk_level: str = "low"
    requires_approval: bool = False
    execution_profile: str = "in_process_restricted"

    def is_allowed(self, context: ToolPermissionContext | None) -> bool:
        """同时应用启用状态、静态用户集合和动态策略。"""

        if not self.enabled:
            return False
        if self.allowed_user_ids is not None:
            if context is None or context.user_id not in self.allowed_user_ids:
                return False
        if self.permission_policy is not None:
            if context is None:
                return False
            return bool(self.permission_policy.is_allowed(context))
        return True

    def response_schema(self) -> dict[str, Any]:
        """生成 Responses API 使用的严格 function tool Schema。"""

        from app.tools.schema import ToolSchemaBuilder

        return ToolSchemaBuilder().build(self)


class BaseTool(ABC):
    """面向复杂工具类的基础抽象；简单函数仍可直接使用 ToolDefinition。"""

    name: str
    description: str
    arguments_model: type[BaseModel]
    allowed_user_ids: frozenset[str] | None = None
    permission_policy: ToolPermissionPolicy | None = None
    enabled: bool = True
    version: str = "1.0"
    tags: frozenset[str] = frozenset()
    side_effect: ToolSideEffect = ToolSideEffect.READ_ONLY
    concurrency_safe: bool = False
    timeout_seconds: float | None = None
    max_result_bytes: int | None = None
    sensitive_fields: frozenset[str] = frozenset()
    required_permissions: frozenset[str] = frozenset()
    risk_level: str = "low"
    requires_approval: bool = False
    execution_profile: str = "in_process_restricted"

    @property
    def parameters_schema(self) -> dict[str, Any]:
        """提供任务要求的参数 Schema 接口。"""

        from app.tools.schema import ToolSchemaBuilder

        return ToolSchemaBuilder().parameters_schema(self.to_definition())

    @abstractmethod
    async def execute(self, arguments: BaseModel, context: ToolContext) -> Any:
        """执行工具；参数在进入此方法前已由 ToolExecutor 完成校验。"""

        raise NotImplementedError

    def to_definition(self) -> ToolDefinition:
        """转成 Registry 的统一组合式定义。"""

        return ToolDefinition(
            name=self.name,
            description=self.description,
            arguments_model=self.arguments_model,
            handler=self.execute,
            allowed_user_ids=self.allowed_user_ids,
            permission_policy=self.permission_policy,
            enabled=self.enabled,
            version=self.version,
            tags=self.tags,
            side_effect=self.side_effect,
            concurrency_safe=self.concurrency_safe,
            timeout_seconds=self.timeout_seconds,
            max_result_bytes=self.max_result_bytes,
            sensitive_fields=self.sensitive_fields,
            required_permissions=self.required_permissions,
            risk_level=self.risk_level,
            requires_approval=self.requires_approval,
            execution_profile=self.execution_profile,
        )


@dataclass(frozen=True, slots=True)
class ToolExecutionResult:
    """一次工具调用结果，同时保留 call_id 供模型关联。"""

    call_id: str
    name: str
    success: bool
    output: Any = None
    error_code: str | None = None
    error_message: str | None = None
    execution_time_ms: float = 0
    result_summary: str = ""
    retryable: bool = False

    @property
    def tool_call_id(self) -> str:
        """Phase 10 标准字段名；call_id 作为旧接口继续保留。"""

        return self.call_id

    @property
    def tool_name(self) -> str:
        return self.name

    @property
    def data(self) -> Any:
        return self.output

    @property
    def error(self) -> dict[str, Any] | None:
        if self.success:
            return None
        return {
            "code": self.error_code or "TOOL_ERROR",
            "message": self.error_message or "Tool execution failed",
            "retryable": self.retryable,
        }

    def to_standard_dict(self) -> dict[str, Any]:
        """输出 Phase 10 统一结果结构，同时不破坏 Phase 5 字段访问。"""

        return {
            "tool_call_id": self.tool_call_id,
            "tool_name": self.tool_name,
            "success": self.success,
            "data": self.data if self.success else None,
            "error": self.error,
            "execution_time_ms": self.execution_time_ms,
            "result_summary": self.result_summary,
        }
