"""计划 DAG 的状态协调器；本阶段不直接执行任何工具。"""

from collections.abc import Mapping, Set
from typing import Any

from app.agent.planning.exceptions import (
    InvalidPlanTransition,
    PlanValidationError,
    ReplanLimitExceeded,
)
from app.agent.planning.models import (
    PlanCondition,
    PlanConditionOperator,
    PlanFailurePolicy,
    PlanSchema,
    PlanStep,
    PlanStepStatus,
)

_TERMINAL = {
    PlanStepStatus.COMPLETED,
    PlanStepStatus.SKIPPED,
    PlanStepStatus.FAILED,
}


class PlanExecutor:
    """只负责顺序、条件和状态迁移，所有真实动作留给 ToolExecutor。"""

    @staticmethod
    def execution_order(plan: PlanSchema) -> tuple[str, ...]:
        return plan._topological_ids()

    @staticmethod
    def ensure_tools_allowed(plan: PlanSchema, allowed_tool_names: Set[str]) -> None:
        denied = sorted(
            {
                step.tool_name
                for step in plan.steps
                if step.tool_name is not None and step.tool_name not in allowed_tool_names
            }
        )
        if denied:
            raise PlanValidationError("plan references tools outside the authorized set")

    def prepare_ready_steps(
        self,
        plan: PlanSchema,
        *,
        observations: Mapping[str, Any] | None = None,
    ) -> tuple[PlanSchema, tuple[PlanStep, ...]]:
        """解析依赖和条件，返回新快照以及当前可运行步骤。"""

        if self.should_stop(plan) or self.needs_replan(plan):
            return plan, ()
        values = observations or {}
        steps = list(plan.steps)
        by_id = {step.id: step for step in steps}
        changed = False
        for index, step in enumerate(steps):
            if step.status not in {PlanStepStatus.PENDING, PlanStepStatus.READY}:
                continue
            dependencies = [by_id[item] for item in step.dependencies]
            if any(item.status is PlanStepStatus.FAILED for item in dependencies):
                steps[index] = step.model_copy(
                    update={
                        "status": PlanStepStatus.SKIPPED,
                        "result_summary": "依赖步骤失败，当前步骤跳过",
                    }
                )
                by_id[step.id] = steps[index]
                changed = True
                continue
            if not all(item.status in {PlanStepStatus.COMPLETED, PlanStepStatus.SKIPPED} for item in dependencies):
                continue
            if step.condition is not None and not self._condition_matches(
                step.condition, values
            ):
                steps[index] = step.model_copy(
                    update={
                        "status": PlanStepStatus.SKIPPED,
                        "result_summary": "步骤条件不成立，已跳过",
                    }
                )
                by_id[step.id] = steps[index]
                changed = True
                continue
            if step.status is not PlanStepStatus.READY:
                steps[index] = step.model_copy(update={"status": PlanStepStatus.READY})
                by_id[step.id] = steps[index]
                changed = True
        prepared = plan.model_copy(update={"steps": tuple(steps)}) if changed else plan
        return prepared, tuple(
            step for step in prepared.steps if step.status is PlanStepStatus.READY
        )

    def start_step(self, plan: PlanSchema, step_id: str) -> PlanSchema:
        step = self._require_step(plan, step_id)
        if step.status is not PlanStepStatus.READY:
            raise InvalidPlanTransition("only a ready step can start")
        return self._replace_step(
            plan,
            step.model_copy(
                update={
                    "status": PlanStepStatus.RUNNING,
                    "attempts": step.attempts + 1,
                }
            ),
        )

    def complete_step(
        self, plan: PlanSchema, step_id: str, *, result_summary: str
    ) -> PlanSchema:
        step = self._require_step(plan, step_id)
        if step.status is not PlanStepStatus.RUNNING:
            raise InvalidPlanTransition("only a running step can complete")
        summary = self._safe_summary(result_summary)
        return self._replace_step(
            plan,
            step.model_copy(
                update={
                    "status": PlanStepStatus.COMPLETED,
                    "result_summary": summary,
                    "error": None,
                }
            ),
        )

    def fail_step(self, plan: PlanSchema, step_id: str, *, error: str) -> PlanSchema:
        step = self._require_step(plan, step_id)
        if step.status is not PlanStepStatus.RUNNING:
            raise InvalidPlanTransition("only a running step can fail")
        return self._replace_step(
            plan,
            step.model_copy(
                update={
                    "status": PlanStepStatus.FAILED,
                    "result_summary": None,
                    "error": self._safe_summary(error),
                }
            ),
        )

    def retry_step(self, plan: PlanSchema, step_id: str) -> PlanSchema:
        step = self._require_step(plan, step_id)
        if step.status is not PlanStepStatus.FAILED:
            raise InvalidPlanTransition("only a failed step can retry")
        if step.attempts > step.max_retries:
            raise InvalidPlanTransition("step retry limit has been exhausted")
        return self._replace_step(
            plan,
            step.model_copy(
                update={
                    "status": PlanStepStatus.PENDING,
                    "result_summary": None,
                    "error": None,
                }
            ),
        )

    @staticmethod
    def should_stop(plan: PlanSchema) -> bool:
        return any(
            step.status is PlanStepStatus.FAILED
            and step.on_failure is PlanFailurePolicy.STOP
            for step in plan.steps
        )

    @staticmethod
    def needs_replan(plan: PlanSchema) -> bool:
        return any(
            step.status is PlanStepStatus.FAILED
            and step.on_failure is PlanFailurePolicy.REPLAN
            for step in plan.steps
        )

    @staticmethod
    def is_terminal(plan: PlanSchema) -> bool:
        return all(step.status in _TERMINAL for step in plan.steps)

    def apply_replan(
        self,
        current: PlanSchema,
        replacement: PlanSchema,
        *,
        max_replans: int,
    ) -> PlanSchema:
        """接受新版本计划，但禁止丢弃或重放已完成步骤。"""

        if current.replan_count >= max_replans:
            raise ReplanLimitExceeded("plan exceeded the configured replan limit")
        if replacement.version != current.version + 1:
            raise PlanValidationError("replacement plan version is invalid")
        replacement_by_id = {step.id: step for step in replacement.steps}
        completed_ids = {
            step.id
            for step in current.steps
            if step.status is PlanStepStatus.COMPLETED
        }
        for completed in (
            step for step in current.steps if step.status is PlanStepStatus.COMPLETED
        ):
            candidate = replacement_by_id.get(completed.id)
            if candidate is None or candidate != completed:
                raise PlanValidationError(
                    "replacement plan must preserve completed steps unchanged"
                )
        if any(
            step.id not in completed_ids
            and (
                step.status is not PlanStepStatus.PENDING
                or step.attempts != 0
                or step.result_summary is not None
                or step.error is not None
            )
            for step in replacement.steps
        ):
            raise PlanValidationError(
                "replacement plan contains forged execution state"
            )
        return replacement.model_copy(
            update={"replan_count": current.replan_count + 1}
        )

    @staticmethod
    def _condition_matches(
        condition: PlanCondition, observations: Mapping[str, Any]
    ) -> bool:
        current: Any = observations.get(condition.source_step)
        found = condition.source_step in observations
        for part in condition.field.split("."):
            if not isinstance(current, Mapping) or part not in current:
                found = False
                current = None
                break
            current = current[part]
        if condition.operator is PlanConditionOperator.EXISTS:
            return found
        if not found:
            return False
        expected = condition.value
        if condition.operator is PlanConditionOperator.EQ:
            return current == expected
        if condition.operator is PlanConditionOperator.NE:
            return current != expected
        try:
            if condition.operator is PlanConditionOperator.GT:
                return current > expected
            if condition.operator is PlanConditionOperator.GTE:
                return current >= expected
            if condition.operator is PlanConditionOperator.LT:
                return current < expected
            if condition.operator is PlanConditionOperator.LTE:
                return current <= expected
        except TypeError:
            return False
        return False

    @staticmethod
    def _require_step(plan: PlanSchema, step_id: str) -> PlanStep:
        for step in plan.steps:
            if step.id == step_id:
                return step
        raise InvalidPlanTransition("plan step does not exist")

    @staticmethod
    def _replace_step(plan: PlanSchema, replacement: PlanStep) -> PlanSchema:
        return plan.model_copy(
            update={
                "steps": tuple(
                    replacement if step.id == replacement.id else step
                    for step in plan.steps
                )
            }
        )

    @staticmethod
    def _safe_summary(value: str) -> str:
        normalized = " ".join(value.strip().split())
        if not normalized:
            raise InvalidPlanTransition("step summary cannot be blank")
        return normalized[:1_000]
