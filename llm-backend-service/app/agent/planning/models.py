"""结构化计划、步骤、有限条件和失败策略。"""

import re
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_STEP_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
_FIELD_PATH = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*){0,7}$")
_FORBIDDEN_CODE = re.compile(
    r"```|<script|\b(?:exec|eval|__import__|subprocess|os\.system)\s*\(|"
    r"\b(?:from\s+\w+\s+import|import\s+\w+)\b|"
    r"\bselect\b.{0,80}\bfrom\b|"
    r"\binsert\b.{0,80}\b(?:into|values)\b|"
    r"\bupdate\b.{0,80}\bset\b|"
    r"\bdelete\b.{0,80}\bfrom\b|"
    r"\b(?:drop|alter|create)\b.{0,80}\btable\b",
    re.IGNORECASE,
)

PlanLiteral = str | int | float | bool | None


def _plain_text(value: str) -> str:
    normalized = " ".join(value.strip().split())
    if not normalized:
        raise ValueError("plan text cannot be blank")
    if "\x00" in normalized or _FORBIDDEN_CODE.search(normalized):
        raise ValueError("plan text must not contain executable code or SQL")
    return normalized


class PlanStepStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"


class PlanConditionOperator(StrEnum):
    EQ = "eq"
    NE = "ne"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    EXISTS = "exists"


class PlanFailurePolicy(StrEnum):
    STOP = "stop"
    CONTINUE = "continue"
    REPLAN = "replan"


class PlanCondition(BaseModel):
    """有限声明式条件；不接受 Python、SQL 或表达式字符串。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_step: str = Field(min_length=1, max_length=64)
    field: str = Field(min_length=1, max_length=256)
    operator: PlanConditionOperator
    value: PlanLiteral = None

    @field_validator("source_step")
    @classmethod
    def validate_source_step(cls, value: str) -> str:
        if not _STEP_ID.fullmatch(value):
            raise ValueError("condition source_step is invalid")
        return value

    @field_validator("field")
    @classmethod
    def validate_field(cls, value: str) -> str:
        normalized = value.strip()
        if not _FIELD_PATH.fullmatch(normalized):
            raise ValueError("condition field must be a safe dotted path")
        return normalized

    @model_validator(mode="after")
    def validate_exists_value(self) -> Self:
        if self.operator is PlanConditionOperator.EXISTS and self.value is not None:
            raise ValueError("exists condition must use a null value")
        return self


class PlanStep(BaseModel):
    """一个计划步骤的不可变状态快照。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=1_000)
    status: PlanStepStatus = PlanStepStatus.PENDING
    dependencies: tuple[str, ...] = Field(default=(), max_length=20)
    condition: PlanCondition | None = None
    tool_name: str | None = Field(default=None, min_length=1, max_length=64)
    max_retries: int = Field(default=0, ge=0, le=5)
    attempts: int = Field(default=0, ge=0, le=6)
    on_failure: PlanFailurePolicy = PlanFailurePolicy.STOP
    result_summary: str | None = Field(default=None, max_length=1_000)
    error: str | None = Field(default=None, max_length=1_000)

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        if not _STEP_ID.fullmatch(value):
            raise ValueError("step id is invalid")
        return value

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str) -> str:
        return _plain_text(value)

    @field_validator("dependencies")
    @classmethod
    def validate_dependencies(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(value)) != len(value):
            raise ValueError("step dependencies must be unique")
        if any(not _STEP_ID.fullmatch(item) for item in value):
            raise ValueError("step dependency id is invalid")
        return value

    @field_validator("tool_name")
    @classmethod
    def normalize_tool_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not _STEP_ID.fullmatch(normalized):
            raise ValueError("tool_name is invalid")
        return normalized

    @model_validator(mode="after")
    def validate_state_payload(self) -> Self:
        if self.id in self.dependencies:
            raise ValueError("step cannot depend on itself")
        if self.condition is not None and self.condition.source_step not in self.dependencies:
            raise ValueError("condition source_step must also be a dependency")
        if self.status in {PlanStepStatus.PENDING, PlanStepStatus.READY}:
            if self.result_summary is not None or self.error is not None:
                raise ValueError("pending/ready step cannot contain a result or error")
        if self.status is PlanStepStatus.RUNNING and self.attempts < 1:
            raise ValueError("running step must have at least one attempt")
        if self.status is PlanStepStatus.COMPLETED:
            if not self.result_summary or self.error is not None:
                raise ValueError("completed step requires result_summary and no error")
        if self.status is PlanStepStatus.FAILED and not self.error:
            raise ValueError("failed step requires error")
        if self.attempts > self.max_retries + 1:
            raise ValueError("step attempts exceed retry policy")
        return self


class PlanSchema(BaseModel):
    """经过 DAG 校验的完整计划。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    goal: str = Field(min_length=1, max_length=2_000)
    version: int = Field(default=1, ge=1, le=100)
    replan_count: int = Field(default=0, ge=0, le=5)
    steps: tuple[PlanStep, ...] = Field(min_length=1, max_length=50)

    @field_validator("goal")
    @classmethod
    def validate_goal(cls, value: str) -> str:
        return _plain_text(value)

    @model_validator(mode="after")
    def validate_graph(self) -> Self:
        ids = [step.id for step in self.steps]
        if len(set(ids)) != len(ids):
            raise ValueError("plan step ids must be unique")
        known = set(ids)
        for step in self.steps:
            missing = set(step.dependencies) - known
            if missing:
                raise ValueError("plan contains unknown dependencies")
        self._topological_ids()
        return self

    def _topological_ids(self) -> tuple[str, ...]:
        remaining = {step.id: set(step.dependencies) for step in self.steps}
        order: list[str] = []
        while remaining:
            ready = [
                step.id
                for step in self.steps
                if step.id in remaining and not remaining[step.id]
            ]
            if not ready:
                raise ValueError("plan dependencies contain a cycle")
            for step_id in ready:
                order.append(step_id)
                remaining.pop(step_id)
            for dependencies in remaining.values():
                dependencies.difference_update(ready)
        return tuple(order)

    @classmethod
    def response_format(cls) -> dict:
        schema = cls.model_json_schema()
        cls._close_objects(schema)
        return {
            "type": "json_schema",
            "name": "agent_plan",
            "description": "返回受控 Agent 任务计划，不包含代码或工具执行结果。",
            "schema": schema,
            "strict": True,
        }

    @classmethod
    def _close_objects(cls, value: object) -> None:
        if isinstance(value, dict):
            if value.get("type") == "object" and "properties" in value:
                value["additionalProperties"] = False
            for nested in value.values():
                cls._close_objects(nested)
        elif isinstance(value, list):
            for nested in value:
                cls._close_objects(nested)


AgentPlan = PlanSchema
