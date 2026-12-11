"""不可由模型或业务 Payload 修改的可信安全上下文。"""

from contextvars import ContextVar
from datetime import UTC, datetime
from enum import StrEnum
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class SecurityContextSource(StrEnum):
    """身份上下文的可信来源。"""

    DEVELOPMENT = "development"
    SIGNED_BEARER = "signed_bearer"
    BACKGROUND_TASK = "background_task"


class AuthenticationContext(BaseModel):
    """只保存已验证的认证事实，不保存原始 Token。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: SecurityContextSource
    authenticated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    issuer: str | None = Field(default=None, max_length=512)
    token_id: str | None = Field(default=None, max_length=256)

    @field_validator("authenticated_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("authenticated_at must be timezone-aware")
        return value


class ResourceScope(BaseModel):
    """授权主体可访问资源的确定性边界。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    department_ids: frozenset[str] = frozenset()
    resource_ids: frozenset[str] = frozenset()
    classifications: frozenset[str] = frozenset({"public", "internal"})


class SecurityContext(BaseModel):
    """在 HTTP、Worker、Agent、Tool 和 RAG 之间传递的可信身份快照。

    Context 本身不可变；子 Agent 只能通过 ``derive`` 取父权限与委派权限的交集，
    从类型层面避免委派时增加权限。
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: str = Field(min_length=1, max_length=128)
    tenant_id: str = Field(min_length=1, max_length=128)
    request_id: str = Field(min_length=1, max_length=128)
    trace_id: str | None = Field(default=None, max_length=128)
    session_id: str | None = Field(default=None, max_length=128)
    conversation_id: UUID | None = None
    agent_id: str | None = Field(default=None, max_length=128)
    workflow_id: UUID | None = None
    roles: frozenset[str] = frozenset()
    permissions: frozenset[str] = frozenset()
    permission_group_ids: frozenset[str] = frozenset()
    resource_scope: ResourceScope = Field(default_factory=ResourceScope)
    authentication: AuthenticationContext
    policy_version: int = Field(default=1, ge=1)

    @field_validator("user_id", "tenant_id", "request_id")
    @classmethod
    def normalize_required(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("security context identifiers cannot be blank")
        return normalized

    @model_validator(mode="after")
    def normalize_sets(self) -> Self:
        for name in ("roles", "permissions"):
            values = getattr(self, name)
            if any(not value.strip() for value in values):
                raise ValueError(f"{name} cannot contain blank values")
        return self

    def derive(
        self,
        *,
        delegated_permissions: frozenset[str],
        agent_id: str | None = None,
        workflow_id: UUID | None = None,
        resource_scope: ResourceScope | None = None,
    ) -> "SecurityContext":
        """派生最小权限子上下文；调用方无法赋予父上下文没有的权限。"""

        child_scope = resource_scope or self.resource_scope
        if not child_scope.department_ids.issubset(self.resource_scope.department_ids):
            raise ValueError("child department scope cannot exceed parent scope")
        if self.resource_scope.resource_ids and not child_scope.resource_ids.issubset(
            self.resource_scope.resource_ids
        ):
            raise ValueError("child resource scope cannot exceed parent scope")
        if not child_scope.classifications.issubset(
            self.resource_scope.classifications
        ):
            raise ValueError("child classification scope cannot exceed parent scope")
        return self.model_copy(
            update={
                "permissions": self.permissions & delegated_permissions,
                "agent_id": agent_id,
                "workflow_id": workflow_id,
                "resource_scope": child_scope,
            }
        )


_security_context: ContextVar[SecurityContext | None] = ContextVar(
    "security_context", default=None
)


def set_security_context_var(context: SecurityContext):
    """仅供认证边界设置请求级 ContextVar。"""

    return _security_context.set(context)


def reset_security_context_var(token: object) -> None:
    _security_context.reset(token)  # type: ignore[arg-type]


def get_security_context_var() -> SecurityContext | None:
    return _security_context.get()
