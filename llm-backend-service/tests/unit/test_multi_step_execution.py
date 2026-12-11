"""Phase 10.9 Planning 与 ToolExecutor 多步骤编排测试。"""

from typing import Any

from pydantic import BaseModel, ConfigDict

from app.agent import (
    AgentConfig,
    AgentContext,
    AgentExecutor,
    AgentRuntime,
    AgentStatus,
    ExecutionController,
    PlanCondition,
    PlanConditionOperator,
    PlanFailurePolicy,
    Planner,
    PlanningAgentExecutor,
    PlanSchema,
    PlanStep,
)
from app.llm.types import GenerationRequest, LLMResponse, TokenUsage, ToolCall
from app.tools.executor import ToolExecutor
from app.tools.registry import ToolRegistry
from app.tools.types import ToolDefinition


class ValueArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: int


class SequenceRouter:
    def __init__(self, responses: list[LLMResponse]) -> None:
        self.responses = list(responses)
        self.requests: list[GenerationRequest] = []
        self.scenarios: list[str] = []

    def select_model(self, *, scenario="default", requested_model=None) -> str:
        return requested_model or "qwen3:8b"

    async def generate(
        self, request: GenerationRequest, *, scenario="default", **kwargs: Any
    ) -> LLMResponse:
        self.requests.append(request)
        self.scenarios.append(scenario)
        return self.responses.pop(0)


def llm_response(
    text: str = "",
    *,
    call: ToolCall | None = None,
    response_id: str = "response",
) -> LLMResponse:
    calls = () if call is None else (call,)
    output_items = () if call is None else (
        {
            "type": "function_call",
            "call_id": call.call_id,
            "name": call.name,
            "arguments": call.arguments,
        },
    )
    return LLMResponse(
        text=text,
        model="qwen3:8b",
        provider_response_id=response_id,
        provider_request_id=None,
        usage=TokenUsage(2, 1, 3),
        tool_calls=calls,
        output_items=output_items,
    )


def plan_response(plan: PlanSchema) -> LLMResponse:
    return llm_response(plan.model_dump_json())


def build_runtime(
    router: SequenceRouter,
    registry: ToolRegistry,
) -> AgentRuntime:
    tool_executor = ToolExecutor(registry, timeout_seconds=1)
    react = AgentExecutor(
        router=router,  # type: ignore[arg-type]
        registry=registry,
        tool_executor=tool_executor,
    )
    planned = PlanningAgentExecutor(
        router=router,  # type: ignore[arg-type]
        registry=registry,
        tool_executor=tool_executor,
        planner=Planner(router),  # type: ignore[arg-type]
    )
    return AgentRuntime(
        executor=react,
        planning_executor=planned,
        controller=ExecutionController(),
    )


def context(*tools: str) -> AgentContext:
    return AgentContext(
        user_id="user-a",
        original_input="查询数据并生成分析报告",
        allowed_tool_names=tools,
    )


async def test_planning_runtime_executes_dependencies_and_summarizes() -> None:
    registry = ToolRegistry()
    calls: list[int] = []

    async def query(arguments: ValueArguments, tool_context) -> dict:
        calls.append(arguments.value)
        return {"value": arguments.value * 2}

    registry.register(
        ToolDefinition(
            name="query_value",
            description="查询一个测试值",
            arguments_model=ValueArguments,
            handler=query,
        )
    )
    generated = PlanSchema(
        goal="查询并分析数据",
        steps=(
            PlanStep(id="query", description="查询数据", tool_name="query_value"),
            PlanStep(id="analyze", description="分析查询结果", dependencies=("query",)),
        ),
    )
    router = SequenceRouter(
        [
            plan_response(generated),
            llm_response(call=ToolCall("call-1", "query_value", '{"value":4}')),
            llm_response("查询结果为 8，数据正常"),
            llm_response("最终结论：查询值为 8，数据正常。"),
        ]
    )

    result = await build_runtime(router, registry).run(
        context=context("query_value"),
        config=AgentConfig(enable_planning=True, max_steps=10),
        request_id="request-plan",
    )

    assert result.status is AgentStatus.COMPLETED
    assert result.final_answer == "最终结论：查询值为 8，数据正常。"
    assert result.tool_call_count == 1
    assert result.current_step == 4
    assert result.usage.total_tokens == 12
    assert calls == [4]
    assert router.scenarios == [
        "agent_planning",
        "agent_planning_step",
        "agent_planning_step",
        "agent_planning_summary",
    ]
    # 工具步骤只能看到指定工具，并强制使用 Function Calling。
    assert len(router.requests[1].tools) == 1
    assert router.requests[1].tool_choice == "required"
    assert router.requests[1].parallel_tool_calls is False


async def test_condition_false_skips_branch_without_calling_its_tool() -> None:
    registry = ToolRegistry()
    executed: list[str] = []

    async def status(arguments: ValueArguments, tool_context) -> dict:
        executed.append("status")
        return {"exception_count": 0}

    async def rules(arguments: ValueArguments, tool_context) -> dict:
        executed.append("rules")
        return {"rule": "never reached"}

    for name, handler in (("query_status", status), ("query_rules", rules)):
        registry.register(
            ToolDefinition(
                name=name,
                description=name,
                arguments_model=ValueArguments,
                handler=handler,
            )
        )
    generated = PlanSchema(
        goal="有异常时查询规则",
        steps=(
            PlanStep(id="status", description="查询状态", tool_name="query_status"),
            PlanStep(
                id="rules",
                description="查询异常规则",
                dependencies=("status",),
                condition=PlanCondition(
                    source_step="status",
                    field="exception_count",
                    operator=PlanConditionOperator.GT,
                    value=0,
                ),
                tool_name="query_rules",
            ),
        ),
    )
    router = SequenceRouter(
        [
            plan_response(generated),
            llm_response(call=ToolCall("call-status", "query_status", '{"value":1}')),
            llm_response("未发现异常，因此未查询业务规则。"),
        ]
    )

    result = await build_runtime(router, registry).run(
        context=context("query_status", "query_rules"),
        config=AgentConfig(enable_planning=True),
    )

    assert result.status is AgentStatus.COMPLETED
    assert result.tool_call_count == 1
    assert executed == ["status"]
    assert len(router.requests) == 3


async def test_retryable_tool_failure_is_retried_within_plan_limit() -> None:
    registry = ToolRegistry()
    attempts = 0

    async def unstable(arguments: ValueArguments, tool_context) -> dict:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("temporary")
        return {"value": arguments.value}

    registry.register(
        ToolDefinition(
            name="unstable_tool",
            description="第一次失败、第二次成功",
            arguments_model=ValueArguments,
            handler=unstable,
        )
    )
    generated = PlanSchema(
        goal="有限重试",
        steps=(
            PlanStep(
                id="unstable",
                description="调用不稳定工具",
                tool_name="unstable_tool",
                max_retries=1,
            ),
        ),
    )
    router = SequenceRouter(
        [
            plan_response(generated),
            llm_response(call=ToolCall("call-1", "unstable_tool", '{"value":2}')),
            llm_response(call=ToolCall("call-2", "unstable_tool", '{"value":2}')),
            llm_response("重试成功，任务完成。"),
        ]
    )

    result = await build_runtime(router, registry).run(
        context=context("unstable_tool"),
        config=AgentConfig(enable_planning=True),
    )

    assert result.status is AgentStatus.COMPLETED
    assert result.tool_call_count == 2
    assert attempts == 2


async def test_non_retryable_tool_failure_stops_plan() -> None:
    registry = ToolRegistry()

    async def query(arguments: ValueArguments, tool_context) -> dict:
        return {"value": arguments.value}

    registry.register(
        ToolDefinition(
            name="strict_tool",
            description="严格参数工具",
            arguments_model=ValueArguments,
            handler=query,
        )
    )
    generated = PlanSchema(
        goal="参数失败后停止",
        steps=(
            PlanStep(id="strict", description="调用严格工具", tool_name="strict_tool"),
        ),
    )
    router = SequenceRouter(
        [
            plan_response(generated),
            llm_response(call=ToolCall("bad-call", "strict_tool", "not-json")),
        ]
    )

    result = await build_runtime(router, registry).run(
        context=context("strict_tool"),
        config=AgentConfig(enable_planning=True),
    )

    assert result.status is AgentStatus.FAILED
    assert result.error is not None
    assert result.error.code == "PLAN_STEP_FAILED"
    assert result.tool_call_count == 1


async def test_failed_step_can_trigger_bounded_replan() -> None:
    registry = ToolRegistry()

    async def strict(arguments: ValueArguments, tool_context) -> dict:
        return {"value": arguments.value}

    registry.register(
        ToolDefinition(
            name="strict_tool",
            description="严格工具",
            arguments_model=ValueArguments,
            handler=strict,
        )
    )
    first = PlanSchema(
        goal="失败后调整计划",
        steps=(
            PlanStep(
                id="old",
                description="尝试严格查询",
                tool_name="strict_tool",
                on_failure=PlanFailurePolicy.REPLAN,
            ),
        ),
    )
    replacement = PlanSchema(
        goal="改用已有信息完成",
        version=2,
        steps=(PlanStep(id="fallback", description="说明查询限制"),),
    )
    router = SequenceRouter(
        [
            plan_response(first),
            llm_response(call=ToolCall("bad-call", "strict_tool", "{}")),
            plan_response(replacement),
            llm_response("查询参数不足，无法执行严格查询。"),
            llm_response("最终结论：由于缺少必要参数，本次未获得查询数据。"),
        ]
    )

    result = await build_runtime(router, registry).run(
        context=context("strict_tool"),
        config=AgentConfig(enable_planning=True, max_replans=1),
    )

    assert result.status is AgentStatus.COMPLETED
    assert result.tool_call_count == 1
    assert router.scenarios.count("agent_planning") == 2


async def test_continue_policy_preserves_independent_partial_success() -> None:
    registry = ToolRegistry()

    async def strict(arguments: ValueArguments, tool_context) -> dict:
        return {"value": arguments.value}

    registry.register(
        ToolDefinition(
            name="strict_tool",
            description="严格参数工具",
            arguments_model=ValueArguments,
            handler=strict,
        )
    )
    generated = PlanSchema(
        goal="保留不相关步骤的部分成功",
        steps=(
            PlanStep(
                id="failed",
                description="执行可能失败的查询",
                tool_name="strict_tool",
                on_failure=PlanFailurePolicy.CONTINUE,
            ),
            PlanStep(id="dependent", description="依赖查询结果", dependencies=("failed",)),
            PlanStep(id="independent", description="完成独立分析"),
        ),
    )
    router = SequenceRouter(
        [
            plan_response(generated),
            llm_response(call=ToolCall("bad", "strict_tool", "{}")),
            llm_response("独立分析已完成"),
            llm_response("查询失败，但独立分析已完成；依赖步骤已跳过。"),
        ]
    )

    result = await build_runtime(router, registry).run(
        context=context("strict_tool"),
        config=AgentConfig(enable_planning=True),
    )

    assert result.status is AgentStatus.COMPLETED
    assert result.tool_call_count == 1
    summary_payload = str(router.requests[-1].input)
    assert '"status":"failed"' in summary_payload
    assert '"status":"skipped"' in summary_payload
    assert '"status":"completed"' in summary_payload


async def test_planning_runtime_fails_closed_for_unauthorized_plan_tool() -> None:
    registry = ToolRegistry()
    generated = PlanSchema(
        goal="尝试越权",
        steps=(
            PlanStep(id="secret", description="调用隐藏工具", tool_name="admin_tool"),
        ),
    )
    router = SequenceRouter([plan_response(generated)])

    result = await build_runtime(router, registry).run(
        context=context("admin_tool"),
        config=AgentConfig(enable_planning=True),
    )

    assert result.status is AgentStatus.FAILED
    assert result.error is not None
    assert result.error.code == "PLAN_VALIDATION_ERROR"
    assert result.tool_call_count == 0


async def test_planning_runtime_enforces_model_step_and_tool_call_limits() -> None:
    registry = ToolRegistry()

    async def query(arguments: ValueArguments, tool_context) -> dict:
        return {"value": arguments.value}

    registry.register(
        ToolDefinition(
            name="query_value",
            description="查询测试值",
            arguments_model=ValueArguments,
            handler=query,
        )
    )
    single = PlanSchema(
        goal="步骤上限",
        steps=(PlanStep(id="analysis", description="分析已有信息"),),
    )
    max_step_router = SequenceRouter([plan_response(single)])
    result = await build_runtime(max_step_router, registry).run(
        context=context(),
        config=AgentConfig(enable_planning=True, max_steps=1),
    )
    assert result.status is AgentStatus.FAILED
    assert result.error is not None
    assert result.error.code == "AGENT_MAX_STEPS_EXCEEDED"

    two_tools = PlanSchema(
        goal="工具次数上限",
        steps=(
            PlanStep(id="first", description="第一次查询", tool_name="query_value"),
            PlanStep(
                id="second",
                description="第二次查询",
                dependencies=("first",),
                tool_name="query_value",
            ),
        ),
    )
    max_tool_router = SequenceRouter(
        [
            plan_response(two_tools),
            llm_response(call=ToolCall("call-1", "query_value", '{"value":1}')),
            llm_response(call=ToolCall("call-2", "query_value", '{"value":2}')),
        ]
    )
    result = await build_runtime(max_tool_router, registry).run(
        context=context("query_value"),
        config=AgentConfig(enable_planning=True, max_tool_calls=1),
    )
    assert result.status is AgentStatus.FAILED
    assert result.error is not None
    assert result.error.code == "AGENT_MAX_TOOL_CALLS_EXCEEDED"
    assert result.tool_call_count == 1


async def test_planning_runtime_rejects_wrong_tool_and_invalid_final_answer() -> None:
    registry = ToolRegistry()

    async def query(arguments: ValueArguments, tool_context) -> dict:
        return {"value": arguments.value}

    for name in ("expected_tool", "other_tool"):
        registry.register(
            ToolDefinition(
                name=name,
                description=name,
                arguments_model=ValueArguments,
                handler=query,
            )
        )
    tool_plan = PlanSchema(
        goal="只能调用指定工具",
        steps=(
            PlanStep(id="expected", description="调用指定工具", tool_name="expected_tool"),
        ),
    )
    wrong_router = SequenceRouter(
        [
            plan_response(tool_plan),
            llm_response(call=ToolCall("wrong", "other_tool", '{"value":1}')),
        ]
    )
    result = await build_runtime(wrong_router, registry).run(
        context=context("expected_tool", "other_tool"),
        config=AgentConfig(enable_planning=True),
    )
    assert result.status is AgentStatus.FAILED
    assert result.error is not None
    assert result.error.code == "PLAN_STEP_FAILED"
    assert result.tool_call_count == 0

    analysis_plan = PlanSchema(
        goal="最终汇总校验",
        steps=(PlanStep(id="analysis", description="完成分析"),),
    )
    invalid_final_router = SequenceRouter(
        [plan_response(analysis_plan), llm_response("分析完成"), llm_response("")]
    )
    result = await build_runtime(invalid_final_router, ToolRegistry()).run(
        context=context(),
        config=AgentConfig(enable_planning=True),
    )
    assert result.status is AgentStatus.FAILED
    assert result.error is not None
    assert result.error.code == "PLAN_FINAL_RESPONSE_INVALID"


async def test_runtime_keeps_react_as_default_when_planning_is_disabled() -> None:
    router = SequenceRouter([llm_response("ReAct 默认回答")])
    result = await build_runtime(router, ToolRegistry()).run(
        context=context(),
        config=AgentConfig(enable_planning=False),
    )

    assert result.status is AgentStatus.COMPLETED
    assert result.final_answer == "ReAct 默认回答"
    assert router.scenarios == ["agent"]
