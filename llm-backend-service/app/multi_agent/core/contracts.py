"""任务计划、通信和 API 共用的 Pydantic 契约。"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.multi_agent.core.enums import AgentMessageType


class CollaborationPolicy(BaseModel):
    """协作预算；API 请求只能使用部署上限内的值。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_tasks: int = Field(default=32, ge=1, le=128)
    max_parallel_agents: int = Field(default=4, ge=1, le=16)
    max_depth: int = Field(default=3, ge=0, le=8)
    max_rounds: int = Field(default=4, ge=1, le=10)
    max_attempts_per_task: int = Field(default=2, ge=1, le=5)
    max_execution_seconds: int = Field(default=900, ge=1, le=7200)
    max_llm_calls: int = Field(default=64, ge=1, le=1000)
    max_total_tokens: int = Field(default=100_000, ge=1, le=10_000_000)
    max_estimated_cost: float | None = Field(default=None, gt=0, le=100_000)


class DelegationTaskSpec(BaseModel):
    """Planner 输出的单个结构化 DAG 节点。"""

    model_config = ConfigDict(extra="forbid")

    task_key: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.-]+$")
    title: str = Field(min_length=1, max_length=256)
    objective: str = Field(min_length=1, max_length=20_000)
    capability: str = Field(min_length=2, max_length=64)
    input: dict[str, Any] = Field(default_factory=dict)
    dependencies: list[str] = Field(default_factory=list, max_length=64)
    parent_task_key: str | None = Field(default=None, max_length=128)
    priority: int = Field(default=100, ge=0, le=10_000)

    @field_validator("dependencies")
    @classmethod
    def unique_dependencies(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("task dependencies must be unique")
        return value


class DelegationPlan(BaseModel):
    """可验证、无循环的 Multi-Agent 任务 DAG。"""

    model_config = ConfigDict(extra="forbid")

    version: int = Field(default=1, ge=1)
    tasks: list[DelegationTaskSpec] = Field(min_length=1, max_length=128)
    completion_criteria: list[str] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def validate_dag(self) -> "DelegationPlan":
        by_key = {item.task_key: item for item in self.tasks}
        if len(by_key) != len(self.tasks):
            raise ValueError("task_key must be unique")
        for item in self.tasks:
            if item.task_key in item.dependencies:
                raise ValueError("task cannot depend on itself")
            unknown = set(item.dependencies) - set(by_key)
            if unknown:
                raise ValueError(f"task dependencies are unknown: {sorted(unknown)}")
            if item.parent_task_key is not None and item.parent_task_key not in by_key:
                raise ValueError("parent_task_key must reference a task in the same plan")
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(key: str) -> None:
            if key in visiting:
                raise ValueError("task plan contains a dependency cycle")
            if key in visited:
                return
            visiting.add(key)
            for dependency in by_key[key].dependencies:
                visit(dependency)
            visiting.remove(key)
            visited.add(key)

        for key in by_key:
            visit(key)
        return self


class AgentMessageContract(BaseModel):
    """Agent 间统一消息；source/target 最终由后端路由器确认。"""

    model_config = ConfigDict(extra="forbid")

    message_id: UUID = Field(default_factory=uuid4)
    collaboration_id: UUID
    task_id: UUID | None = None
    source_agent: str = Field(min_length=1, max_length=128)
    target_agent: str = Field(min_length=1, max_length=128)
    message_type: AgentMessageType
    payload_schema: str = Field(min_length=2, max_length=128)
    payload: dict[str, Any]
    correlation_id: str = Field(min_length=1, max_length=128)
    causation_id: UUID | None = None
    created_at: datetime | None = None


class ReviewDecision(BaseModel):
    """Reviewer 的结构化决定。"""

    model_config = ConfigDict(extra="forbid")

    decision: str = Field(pattern="^(pass|revise|human_required|cancelled)$")
    confidence: float = Field(ge=0, le=1)
    reasons: list[str] = Field(default_factory=list, max_length=50)
    missing_fields: list[str] = Field(default_factory=list, max_length=50)
