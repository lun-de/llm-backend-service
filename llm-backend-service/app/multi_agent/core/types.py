"""Multi-Agent Agent Definition、权限和可用性领域类型。"""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

_AGENT_ID = re.compile(r"^[a-z][a-z0-9_.-]{1,127}$")
_VERSION = re.compile(r"^[0-9]+\.[0-9]+(?:\.[0-9]+)?$")
_CAPABILITY = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
_TOOL_NAME = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")


class AgentLifecycleStatus(StrEnum):
    """Definition 在 Registry 中的运行状态，不代表某次执行的状态。"""

    READY = "ready"
    DISABLED = "disabled"
    UNAVAILABLE = "unavailable"


class AgentMetadata(BaseModel):
    """不参与权限判断的可展示元数据。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    owner: str = Field(default="platform", min_length=1, max_length=128)
    tags: frozenset[str] = frozenset()
    labels: dict[str, str] = Field(default_factory=dict)

    @field_validator("owner")
    @classmethod
    def normalize_owner(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("owner cannot be blank")
        return normalized

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, value: frozenset[str]) -> frozenset[str]:
        if any(not item.strip() for item in value):
            raise ValueError("metadata tags cannot contain blank values")
        return frozenset(item.strip() for item in value)

    @field_validator("labels")
    @classmethod
    def validate_labels(cls, value: dict[str, str]) -> dict[str, str]:
        if any(not key.strip() or not item.strip() for key, item in value.items()):
            raise ValueError("metadata labels cannot contain blank keys or values")
        return {key.strip(): item.strip() for key, item in value.items()}


@dataclass(frozen=True, slots=True)
class AgentPermissionContext:
    """由后端构造的可信权限上下文，不能由模型参数覆盖。"""

    user_id: str
    tenant_id: str = "dev-tenant"
    roles: frozenset[str] = frozenset()
    permissions: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.user_id.strip():
            raise ValueError("user_id cannot be blank")
        if not self.tenant_id.strip():
            raise ValueError("tenant_id cannot be blank")


class AgentPermissionPolicy(Protocol):
    """Agent 动态权限策略；异常时 Registry 必须 fail closed。"""

    def is_allowed(self, context: AgentPermissionContext) -> bool: ...


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    """启动期注册的不可变 Agent 定义。

    Definition 只描述一种可执行角色；它不是一次运行中的 Agent Instance，也不是
    Agent Execution。后两者将在委派和执行阶段按任务创建。
    """

    agent_id: str
    version: str
    agent_name: str
    description: str
    role: str
    capabilities: frozenset[str]
    input_schema: str
    output_schema: str
    enabled: bool = True
    max_execution_time: float = 300.0
    max_steps: int = 10
    max_tool_calls: int = 20
    allowed_tools: frozenset[str] = frozenset()
    required_permissions: frozenset[str] = frozenset()
    enable_planning: bool = False
    model: str | None = None
    temperature: float | None = None
    prompt_key: str = "agent.react"
    prompt_version: str = "react-v1"
    allowed_user_ids: frozenset[str] | None = None
    permission_policy: AgentPermissionPolicy | None = field(
        default=None, compare=False, repr=False
    )
    metadata: AgentMetadata = field(default_factory=AgentMetadata)

    def __post_init__(self) -> None:
        if not _AGENT_ID.fullmatch(self.agent_id):
            raise ValueError("agent_id must use a lowercase stable identifier")
        if not _VERSION.fullmatch(self.version):
            raise ValueError("agent version must be a numeric semantic version")
        for name, value in (
            ("agent_name", self.agent_name),
            ("description", self.description),
            ("role", self.role),
            ("input_schema", self.input_schema),
            ("output_schema", self.output_schema),
            ("prompt_key", self.prompt_key),
            ("prompt_version", self.prompt_version),
        ):
            if not value.strip():
                raise ValueError(f"{name} cannot be blank")
        if not self.capabilities:
            raise ValueError("agent capabilities cannot be empty")
        if any(not _CAPABILITY.fullmatch(item) for item in self.capabilities):
            raise ValueError("agent capabilities contain an invalid identifier")
        if any(not _TOOL_NAME.fullmatch(item) for item in self.allowed_tools):
            raise ValueError("allowed_tools contains an invalid tool name")
        if any(not item.strip() for item in self.required_permissions):
            raise ValueError("required_permissions cannot contain blank values")
        if self.max_execution_time <= 0 or self.max_execution_time > 3600:
            raise ValueError("max_execution_time must be in (0, 3600]")
        if self.max_steps < 1 or self.max_steps > 100:
            raise ValueError("max_steps must be in [1, 100]")
        if self.max_tool_calls < 0 or self.max_tool_calls > 200:
            raise ValueError("max_tool_calls must be in [0, 200]")
        if self.temperature is not None and not 0 <= self.temperature <= 2:
            raise ValueError("temperature must be in [0, 2]")
        if self.model is not None and not self.model.strip():
            raise ValueError("model cannot be blank")
        if self.allowed_user_ids is not None and any(
            not user_id.strip() for user_id in self.allowed_user_ids
        ):
            raise ValueError("allowed_user_ids cannot contain blank values")

    @property
    def key(self) -> tuple[str, str]:
        """Registry 使用的稳定版本键。"""

        return self.agent_id, self.version

    def is_allowed(self, context: AgentPermissionContext | None) -> bool:
        """应用静态用户限制和动态策略；缺少可信上下文时拒绝受限 Agent。"""

        if self.required_permissions:
            if context is None or not self.required_permissions.issubset(
                context.permissions
            ):
                return False

        if self.allowed_user_ids is not None:
            if context is None or context.user_id not in self.allowed_user_ids:
                return False
        if self.permission_policy is not None:
            if context is None:
                return False
            return bool(self.permission_policy.is_allowed(context))
        return True


class AgentAvailability(BaseModel):
    """某个 Definition 的当前运行可用性快照。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    agent_id: str
    version: str
    status: AgentLifecycleStatus
    reason: str | None = Field(default=None, max_length=512)
    checked_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def available(self) -> bool:
        return self.status == AgentLifecycleStatus.READY
