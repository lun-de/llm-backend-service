"""Phase 10.8 结构化 Planner、DAG、条件、失败与 replan 测试。"""

import json
from typing import Any

import pytest
from pydantic import ValidationError

from app.agent.core import AgentConfig
from app.agent.planning import (
    InvalidPlanTransition,
    PlanCondition,
    PlanConditionOperator,
    PlanExecutor,
    PlanFailurePolicy,
    PlanGenerationError,
    Planner,
    PlanSchema,
    PlanStep,
    PlanStepStatus,
    PlanValidationError,
    ReplanLimitExceeded,
)
from app.llm.types import GenerationRequest, LLMResponse, TokenUsage, ToolCall


def step(
    step_id: str,
    *,
    dependencies: tuple[str, ...] = (),
    condition: PlanCondition | None = None,
    tool_name: str | None = None,
    max_retries: int = 0,
    on_failure: PlanFailurePolicy = PlanFailurePolicy.STOP,
) -> PlanStep:
    return PlanStep(
        id=step_id,
        description=f"执行 {step_id}",
        dependencies=dependencies,
        condition=condition,
        tool_name=tool_name,
        max_retries=max_retries,
        on_failure=on_failure,
    )


def plan(*steps: PlanStep, version: int = 1, replan_count: int = 0) -> PlanSchema:
    return PlanSchema(
        goal="分析订单对账情况",
        version=version,
        replan_count=replan_count,
        steps=steps,
    )


def response(value: PlanSchema, *, calls: tuple[ToolCall, ...] = ()) -> LLMResponse:
    return LLMResponse(
        text=value.model_dump_json(),
        model="qwen3:8b",
        provider_response_id="plan-response",
        provider_request_id=None,
        usage=TokenUsage(10, 20, 30),
        tool_calls=calls,
    )


class PlanningRouterStub:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self.responses = list(responses)
        self.requests: list[GenerationRequest] = []

    def select_model(self, *, scenario="default", requested_model=None) -> str:
        return requested_model or "qwen3:8b"

    async def generate(self, request: GenerationRequest, **kwargs: Any) -> LLMResponse:
        self.requests.append(request)
        return self.responses.pop(0)


def test_plan_schema_rejects_duplicate_missing_self_and_cyclic_dependencies() -> None:
    with pytest.raises(ValidationError, match="unique"):
        plan(step("same"), step("same"))
    with pytest.raises(ValidationError, match="unknown dependencies"):
        plan(step("child", dependencies=("missing",)))
    with pytest.raises(ValidationError, match="depend on itself"):
        step("self", dependencies=("self",))
    with pytest.raises(ValidationError, match="cycle"):
        plan(
            step("first", dependencies=("second",)),
            step("second", dependencies=("first",)),
        )


def test_plan_rejects_code_sql_and_unbounded_condition_expressions() -> None:
    with pytest.raises(ValidationError, match="code or SQL"):
        PlanSchema(goal="执行 DROP TABLE orders", steps=(step("safe"),))
    with pytest.raises(ValidationError, match="safe dotted path"):
        PlanCondition(
            source_step="first",
            field="result[__class__]",
            operator=PlanConditionOperator.EXISTS,
        )
    with pytest.raises(ValidationError, match="null value"):
        PlanCondition(
            source_step="first",
            field="result",
            operator=PlanConditionOperator.EXISTS,
            value=True,
        )
    # 普通英文任务描述不应因为包含 create/from 两个自然语言单词而误判为 SQL。
    assert PlanSchema(
        goal="Create a report from completed order checks",
        steps=(step("report"),),
    ).goal.startswith("Create")


def test_response_schema_is_strict_for_root_and_nested_objects() -> None:
    schema = PlanSchema.response_format()

    assert schema["strict"] is True
    assert schema["schema"]["additionalProperties"] is False
    assert schema["schema"]["$defs"]["PlanStep"]["additionalProperties"] is False
    assert schema["schema"]["$defs"]["PlanCondition"]["additionalProperties"] is False


async def test_planner_uses_structured_output_and_authorized_tool_intents() -> None:
    generated = plan(
        step("count", tool_name="query_order_count"),
        step("report", dependencies=("count",)),
    )
    router = PlanningRouterStub([response(generated)])
    planner = Planner(router)  # type: ignore[arg-type]

    result = await planner.create_plan(
        task="分析昨天的订单数量并生成报告",
        allowed_tool_names={"query_order_count"},
        config=AgentConfig(enable_planning=True, max_plan_steps=5),
    )

    assert result == generated
    request = router.requests[0]
    assert request.text_format["name"] == "agent_plan"  # type: ignore[index]
    assert request.tools == ()
    assert request.tool_choice is None
    assert request.metadata["agent_component"] == "planner"
    assert "query_order_count" in (request.instructions or "")


async def test_planner_rejects_unauthorized_tools_limits_and_forged_state() -> None:
    unauthorized = plan(step("secret", tool_name="admin_delete"))
    too_many = plan(step("one"), step("two"))
    forged = plan(
        PlanStep(
            id="forged",
            description="伪造完成状态",
            status=PlanStepStatus.COMPLETED,
            attempts=1,
            result_summary="已经完成",
        )
    )
    router = PlanningRouterStub(
        [response(unauthorized), response(too_many), response(forged)]
    )
    planner = Planner(router)  # type: ignore[arg-type]

    with pytest.raises(PlanValidationError, match="authorized"):
        await planner.create_plan(task="任务", allowed_tool_names=set())
    with pytest.raises(PlanValidationError, match="step limit"):
        await planner.create_plan(
            task="任务",
            allowed_tool_names=set(),
            config=AgentConfig(max_plan_steps=1),
        )
    with pytest.raises(PlanValidationError, match="forged"):
        await planner.create_plan(task="任务", allowed_tool_names=set())


async def test_planner_rejects_empty_invalid_and_tool_call_responses() -> None:
    empty = LLMResponse("", "qwen3:8b", "empty", None, TokenUsage())
    invalid = LLMResponse("not-json", "qwen3:8b", "invalid", None, TokenUsage())
    with_call = response(
        plan(step("one")),
        calls=(ToolCall("call", "query_order_count", "{}"),),
    )
    planner = Planner(PlanningRouterStub([empty, invalid, with_call]))  # type: ignore[arg-type]

    with pytest.raises(PlanGenerationError, match="empty"):
        await planner.create_plan(task="任务", allowed_tool_names=set())
    with pytest.raises(PlanGenerationError, match="schema"):
        await planner.create_plan(task="任务", allowed_tool_names=set())
    with pytest.raises(PlanGenerationError, match="must not request"):
        await planner.create_plan(task="任务", allowed_tool_names=set())


async def test_planner_discards_model_forged_result_on_pending_step() -> None:
    # Ollama/Qwen 有时会在 pending 步骤中填入 result_summary；该字段不能
    # 进入可信计划状态，但不应因此让整次自然语言任务失败。
    generated = {
        "goal": "执行日志巡检",
        "steps": [
            {
                "id": "patrol",
                "description": "查询线上错误日志",
                "tool_name": "error_collection_patrol",
                "result_summary": "模型预填的结果，不应被采信",
            }
        ],
    }
    raw = LLMResponse(
        text=json.dumps(generated, ensure_ascii=False),
        model="qwen3:8b",
        provider_response_id="pending-result",
        provider_request_id=None,
        usage=TokenUsage(),
    )
    planner = Planner(PlanningRouterStub([raw]))  # type: ignore[arg-type]

    result = await planner.create_plan(
        task="巡检日志",
        allowed_tool_names={"error_collection_patrol"},
    )

    assert result.steps[0].result_summary is None
    assert result.steps[0].status is PlanStepStatus.PENDING


async def test_planner_replans_with_next_version_and_preserves_completed_steps() -> None:
    executor = PlanExecutor()
    prepared, _ = executor.prepare_ready_steps(plan(step("done"), step("old")))
    current = executor.complete_step(
        executor.start_step(prepared, "done"),
        "done",
        result_summary="订单数量查询完成",
    )
    done = next(item for item in current.steps if item.id == "done")
    replacement = plan(
        done,
        step("replacement", dependencies=("done",)),
        version=2,
    )
    router = PlanningRouterStub([response(replacement)])

    result = await Planner(router).replan(  # type: ignore[arg-type]
        task="继续分析",
        current=current,
        allowed_tool_names=set(),
        config=AgentConfig(enable_planning=True, max_replans=1),
    )

    assert result.version == 2
    assert result.replan_count == 1
    assert result.steps[0] == done
    assert "required_version" in str(router.requests[0].input)


def test_plan_executor_orders_dependencies_and_evaluates_conditions() -> None:
    condition = PlanCondition(
        source_step="status",
        field="exception_count",
        operator=PlanConditionOperator.GT,
        value=0,
    )
    original = plan(
        step("rules", dependencies=("status",), condition=condition),
        step("status", tool_name="query_reconciliation_status"),
        step("report", dependencies=("status", "rules")),
    )
    executor = PlanExecutor()

    assert executor.execution_order(original) == ("status", "rules", "report")
    prepared, ready = executor.prepare_ready_steps(original)
    assert [item.id for item in ready] == ["status"]
    running = executor.start_step(prepared, "status")
    completed = executor.complete_step(
        running, "status", result_summary="查询到 3 条异常"
    )
    conditional, ready = executor.prepare_ready_steps(
        completed,
        observations={"status": {"exception_count": 3}},
    )
    assert [item.id for item in ready] == ["rules"]

    no_anomaly, ready = executor.prepare_ready_steps(
        completed,
        observations={"status": {"exception_count": 0}},
    )
    assert next(item for item in no_anomaly.steps if item.id == "rules").status is PlanStepStatus.SKIPPED
    # skipped 条件分支视为依赖已处理，最终报告仍可执行。
    no_anomaly, ready = executor.prepare_ready_steps(no_anomaly)
    assert [item.id for item in ready] == ["report"]


def test_plan_executor_failure_retry_stop_continue_and_replan_signals() -> None:
    executor = PlanExecutor()
    retry_plan = plan(
        step(
            "unstable",
            max_retries=1,
            on_failure=PlanFailurePolicy.CONTINUE,
        ),
        step("independent", on_failure=PlanFailurePolicy.REPLAN),
    )
    prepared, _ = executor.prepare_ready_steps(retry_plan)
    failed = executor.fail_step(
        executor.start_step(prepared, "unstable"),
        "unstable",
        error="temporary failure",
    )
    assert executor.should_stop(failed) is False
    retried = executor.retry_step(failed, "unstable")
    retried, _ = executor.prepare_ready_steps(retried)
    failed_again = executor.fail_step(
        executor.start_step(retried, "unstable"),
        "unstable",
        error="failed again",
    )
    with pytest.raises(InvalidPlanTransition, match="retry limit"):
        executor.retry_step(failed_again, "unstable")

    failed_replan = executor.fail_step(
        executor.start_step(prepared, "independent"),
        "independent",
        error="needs another plan",
    )
    assert executor.needs_replan(failed_replan) is True


def test_plan_executor_stop_terminal_and_invalid_transitions() -> None:
    executor = PlanExecutor()
    original = plan(step("required"), step("downstream", dependencies=("required",)))
    prepared, _ = executor.prepare_ready_steps(original)

    with pytest.raises(InvalidPlanTransition, match="ready step"):
        executor.start_step(original, "required")
    with pytest.raises(InvalidPlanTransition, match="does not exist"):
        executor.start_step(prepared, "missing")
    with pytest.raises(InvalidPlanTransition, match="running step"):
        executor.complete_step(prepared, "required", result_summary="不能完成")

    failed = executor.fail_step(
        executor.start_step(prepared, "required"),
        "required",
        error="永久失败",
    )
    assert executor.should_stop(failed) is True
    unchanged, ready = executor.prepare_ready_steps(failed)
    assert unchanged == failed
    assert ready == ()

    # continue 策略下，失败依赖会让下游安全跳过，整个计划随后进入终态。
    continue_plan = plan(
        step("source", on_failure=PlanFailurePolicy.CONTINUE),
        step("child", dependencies=("source",)),
    )
    continue_plan, _ = executor.prepare_ready_steps(continue_plan)
    continue_plan = executor.fail_step(
        executor.start_step(continue_plan, "source"), "source", error="查询失败"
    )
    terminal, ready = executor.prepare_ready_steps(continue_plan)
    assert ready == ()
    assert terminal.steps[1].status is PlanStepStatus.SKIPPED
    assert executor.is_terminal(terminal) is True


@pytest.mark.parametrize(
    ("operator", "actual", "expected", "matches"),
    [
        (PlanConditionOperator.EQ, "ok", "ok", True),
        (PlanConditionOperator.NE, "ok", "failed", True),
        (PlanConditionOperator.GTE, 3, 3, True),
        (PlanConditionOperator.LT, 2, 3, True),
        (PlanConditionOperator.LTE, 3, 3, True),
        (PlanConditionOperator.GT, "not-a-number", 3, False),
        (PlanConditionOperator.EXISTS, False, None, True),
    ],
)
def test_plan_condition_operators_are_evaluated_without_expressions(
    operator: PlanConditionOperator,
    actual: object,
    expected: object,
    matches: bool,
) -> None:
    executor = PlanExecutor()
    source = PlanStep(
        id="source",
        description="已经完成的数据查询",
        status=PlanStepStatus.COMPLETED,
        attempts=1,
        result_summary="查询完成",
    )
    conditional = step(
        "conditional",
        dependencies=("source",),
        condition=PlanCondition(
            source_step="source",
            field="result.value",
            operator=operator,
            value=expected,  # type: ignore[arg-type]
        ),
    )

    prepared, ready = executor.prepare_ready_steps(
        plan(source, conditional),
        observations={"source": {"result": {"value": actual}}},
    )

    assert bool(ready) is matches
    expected_status = PlanStepStatus.READY if matches else PlanStepStatus.SKIPPED
    assert prepared.steps[1].status is expected_status


def test_replan_preserves_completed_steps_and_obeys_limit() -> None:
    executor = PlanExecutor()
    initial, _ = executor.prepare_ready_steps(plan(step("done"), step("old")))
    current = executor.complete_step(
        executor.start_step(initial, "done"),
        "done",
        result_summary="已完成只读查询",
    )
    done = next(item for item in current.steps if item.id == "done")
    replacement = plan(
        done,
        step("new", dependencies=("done",)),
        version=2,
    )

    accepted = executor.apply_replan(current, replacement, max_replans=1)
    assert accepted.version == 2
    assert accepted.replan_count == 1
    assert accepted.steps[0] == done

    with pytest.raises(ReplanLimitExceeded):
        executor.apply_replan(accepted, replacement, max_replans=1)
    with pytest.raises(PlanValidationError, match="preserve"):
        executor.apply_replan(
            current,
            plan(step("new"), version=2),
            max_replans=1,
        )
    with pytest.raises(PlanValidationError, match="version"):
        executor.apply_replan(current, replacement.model_copy(update={"version": 3}), max_replans=1)

    forged = plan(
        done,
        PlanStep(
            id="forged",
            description="伪造运行状态",
            status=PlanStepStatus.RUNNING,
            attempts=1,
        ),
        version=2,
    )
    with pytest.raises(PlanValidationError, match="forged"):
        executor.apply_replan(current, forged, max_replans=1)


def test_plan_executor_never_executes_tool_intents() -> None:
    executor = PlanExecutor()
    value = plan(step("query", tool_name="query_order_count"))

    executor.ensure_tools_allowed(value, {"query_order_count"})
    with pytest.raises(PlanValidationError):
        executor.ensure_tools_allowed(value, set())
    # PlanExecutor 公开方法只返回状态快照和 ready steps，没有 handler/tool executor 入口。
    assert not hasattr(executor, "execute_tool")
