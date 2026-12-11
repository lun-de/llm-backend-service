"""Phase 10.3 Agent Runtime、Loop、超时和取消测试。"""

import asyncio
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict

from app.agent import (
    AgentConfig,
    AgentContext,
    AgentExecutor,
    AgentMessage,
    AgentMessageKind,
    AgentRuntime,
    AgentStatus,
    BaseAgent,
    ExecutionController,
)
from app.llm.exceptions import ProviderTimeoutError
from app.llm.types import GenerationRequest, LLMResponse, TokenUsage, ToolCall
from app.tools.executor import ToolExecutor
from app.tools.registry import ToolRegistry
from app.tools.types import ToolDefinition


class ValueArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: int


class SequenceRouter:
    """按顺序返回可控响应，并保存 Runtime 实际发给 Provider 的请求。"""

    def __init__(self, responses: list[LLMResponse | BaseException]) -> None:
        self.responses = list(responses)
        self.requests: list[GenerationRequest] = []

    def select_model(self, *, scenario="default", requested_model=None) -> str:
        return requested_model or "qwen3:8b"

    async def generate(self, request: GenerationRequest, **kwargs: Any) -> LLMResponse:
        self.requests.append(request)
        value = self.responses.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value


class BlockingRouter(SequenceRouter):
    def __init__(self) -> None:
        super().__init__([])
        self.started = asyncio.Event()

    async def generate(self, request: GenerationRequest, **kwargs: Any) -> LLMResponse:
        self.requests.append(request)
        self.started.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


class TemperatureAgent(BaseAgent):
    supports_temperature = True


def model_response(
    *,
    text: str = "",
    calls: tuple[ToolCall, ...] = (),
    response_id: str = "response",
) -> LLMResponse:
    output_items = tuple(
        {
            "type": "function_call",
            "call_id": call.call_id,
            "name": call.name,
            "arguments": call.arguments,
        }
        for call in calls
    )
    return LLMResponse(
        text=text,
        model="qwen3:8b",
        provider_response_id=response_id,
        provider_request_id=None,
        usage=TokenUsage(input_tokens=2, output_tokens=1, total_tokens=3),
        tool_calls=calls,
        output_items=output_items,
    )


def registry_and_calls() -> tuple[ToolRegistry, list[tuple[str, int]]]:
    registry = ToolRegistry()
    calls: list[tuple[str, int]] = []

    async def first(arguments: ValueArguments, context) -> dict:
        calls.append(("first", arguments.value))
        return {"value": arguments.value * 2, "user_id": context.user_id}

    async def second(arguments: ValueArguments, context) -> dict:
        calls.append(("second", arguments.value))
        return {"value": arguments.value + 1}

    registry.register(
        ToolDefinition(
            name="first_tool",
            description="第一个测试工具",
            arguments_model=ValueArguments,
            handler=first,
        )
    )
    registry.register(
        ToolDefinition(
            name="second_tool",
            description="第二个测试工具",
            arguments_model=ValueArguments,
            handler=second,
        )
    )
    return registry, calls


def build_runtime(
    router,
    *,
    registry: ToolRegistry | None = None,
    controller: ExecutionController | None = None,
    agent: BaseAgent | None = None,
) -> AgentRuntime:
    tool_registry = registry or ToolRegistry()
    executor = AgentExecutor(
        router=router,  # type: ignore[arg-type]
        registry=tool_registry,
        tool_executor=ToolExecutor(tool_registry, timeout_seconds=1),
    )
    return AgentRuntime(
        executor=executor,
        controller=controller,
        agent=agent,
    )


def context(*, tools: tuple[str, ...] = (), history: bool = False) -> AgentContext:
    messages = (
        AgentMessage(kind=AgentMessageKind.INPUT, role="user", content="此前的问题"),
        AgentMessage(
            kind=AgentMessageKind.PROVIDER_OUTPUT,
            role="assistant",
            content="此前的回答",
        ),
    ) if history else ()
    return AgentContext(
        user_id="user-a",
        original_input="执行当前任务",
        conversation_id=None,
        conversation_history=messages,
        allowed_tool_names=tools,
    )


async def test_runtime_completes_plain_answer_and_includes_history() -> None:
    router = SequenceRouter([model_response(text="任务完成")])
    runtime = build_runtime(router, agent=TemperatureAgent())

    result = await runtime.run(
        context=context(history=True),
        config=AgentConfig(temperature=0.3),
        request_id="request-1",
    )

    assert result.status == AgentStatus.COMPLETED
    assert result.final_answer == "任务完成"
    assert result.current_step == 1
    assert result.usage.total_tokens == 3
    assert router.requests[0].input == [
        {"role": "user", "content": "此前的问题"},
        {"role": "assistant", "content": "此前的回答"},
        {"role": "user", "content": "执行当前任务"},
    ]
    assert router.requests[0].temperature == 0.3
    assert router.requests[0].metadata["request_id"] == "request-1"


async def test_runtime_executes_single_tool_and_preserves_function_call_id() -> None:
    registry, calls = registry_and_calls()
    tool_call = ToolCall("call-1", "first_tool", '{"value":4}')
    router = SequenceRouter(
        [
            model_response(calls=(tool_call,), response_id="r1"),
            model_response(text="工具结果是 8", response_id="r2"),
        ]
    )
    runtime = build_runtime(router, registry=registry)

    result = await runtime.run(
        context=context(tools=("first_tool",)),
        request_id="request-1",
    )

    assert result.status == AgentStatus.COMPLETED
    assert result.tool_call_count == 1
    assert result.current_step == 2
    assert result.usage.total_tokens == 6
    assert calls == [("first", 4)]
    second_input = router.requests[1].input
    assert second_input[-2]["type"] == "function_call"
    assert second_input[-2]["call_id"] == "call-1"
    assert second_input[-1]["type"] == "function_call_output"
    assert second_input[-1]["call_id"] == "call-1"


async def test_runtime_supports_multiple_tools_in_one_model_response() -> None:
    registry, calls = registry_and_calls()
    router = SequenceRouter(
        [
            model_response(
                calls=(
                    ToolCall("call-1", "first_tool", '{"value":2}'),
                    ToolCall("call-2", "second_tool", '{"value":5}'),
                )
            ),
            model_response(text="两个工具均已执行"),
        ]
    )

    result = await build_runtime(router, registry=registry).run(
        context=context(tools=("first_tool", "second_tool")),
        request_id="request-1",
    )

    assert result.status == AgentStatus.COMPLETED
    assert result.tool_call_count == 2
    assert sorted(calls) == [("first", 2), ("second", 5)]
    outputs = router.requests[1].input[-2:]
    assert [item["call_id"] for item in outputs] == ["call-1", "call-2"]


async def test_runtime_supports_continuous_tool_rounds() -> None:
    registry, calls = registry_and_calls()
    router = SequenceRouter(
        [
            model_response(calls=(ToolCall("call-1", "first_tool", '{"value":1}'),)),
            model_response(calls=(ToolCall("call-2", "second_tool", '{"value":3}'),)),
            model_response(text="连续查询完成"),
        ]
    )

    result = await build_runtime(router, registry=registry).run(
        context=context(tools=("first_tool", "second_tool")),
        request_id="request-1",
    )

    assert result.status == AgentStatus.COMPLETED
    assert result.current_step == 3
    assert result.tool_call_count == 2
    assert calls == [("first", 1), ("second", 3)]
    assert len(router.requests[2].input) == 5


async def test_runtime_enforces_step_limit_after_completed_tool_observation() -> None:
    registry, calls = registry_and_calls()
    router = SequenceRouter(
        [model_response(calls=(ToolCall("call-1", "first_tool", '{"value":1}'),))]
    )

    result = await build_runtime(router, registry=registry).run(
        context=context(tools=("first_tool",)),
        config=AgentConfig(max_steps=1),
        request_id="request-1",
    )

    assert result.status == AgentStatus.FAILED
    assert result.error.code == "AGENT_MAX_STEPS_EXCEEDED"  # type: ignore[union-attr]
    assert result.current_step == 1
    assert result.tool_call_count == 1
    assert calls == [("first", 1)]


async def test_runtime_rejects_tool_batch_before_exceeding_call_limit() -> None:
    registry, calls = registry_and_calls()
    router = SequenceRouter(
        [
            model_response(
                calls=(
                    ToolCall("call-1", "first_tool", '{"value":1}'),
                    ToolCall("call-2", "second_tool", '{"value":2}'),
                )
            )
        ]
    )

    result = await build_runtime(router, registry=registry).run(
        context=context(tools=("first_tool", "second_tool")),
        config=AgentConfig(max_tool_calls=1),
        request_id="request-1",
    )

    assert result.status == AgentStatus.FAILED
    assert result.error.code == "AGENT_MAX_TOOL_CALLS_EXCEEDED"  # type: ignore[union-attr]
    assert result.tool_call_count == 0
    assert calls == []


async def test_controller_converts_total_timeout_to_failed_result() -> None:
    router = BlockingRouter()
    result = await build_runtime(router).run(
        context=context(),
        config=AgentConfig(timeout_seconds=0.01),
        request_id="request-1",
    )

    assert result.status == AgentStatus.FAILED
    assert result.error.code == "AGENT_TIMEOUT"  # type: ignore[union-attr]


async def test_runtime_supports_explicit_task_cancellation() -> None:
    router = BlockingRouter()
    controller = ExecutionController()
    runtime = build_runtime(router, controller=controller)
    task_id = uuid4()
    execution = asyncio.create_task(
        runtime.run(
            context=context(),
            config=AgentConfig(timeout_seconds=10),
            request_id="request-1",
            task_id=task_id,
        )
    )
    await router.started.wait()

    assert task_id in controller.active_task_ids
    assert runtime.cancel(task_id) is True
    result = await execution

    assert result.status == AgentStatus.CANCELLED
    assert task_id not in controller.active_task_ids
    assert runtime.cancel(task_id) is False


async def test_runtime_normalizes_model_error_and_empty_response() -> None:
    provider_error = await build_runtime(
        SequenceRouter([ProviderTimeoutError("upstream secret")])
    ).run(context=context(), request_id="request-1")
    empty = await build_runtime(SequenceRouter([model_response(text="")])).run(
        context=context(), request_id="request-2"
    )

    assert provider_error.status == AgentStatus.FAILED
    assert provider_error.error.code == "PROVIDER_TIMEOUT"  # type: ignore[union-attr]
    assert "secret" not in provider_error.error.message  # type: ignore[union-attr]
    assert empty.status == AgentStatus.FAILED
    assert empty.error.code == "AGENT_EMPTY_MODEL_RESPONSE"  # type: ignore[union-attr]
    assert empty.current_step == 1
    assert empty.usage.total_tokens == 3


async def test_runtime_rejects_mismatched_provider_tool_output_protocol() -> None:
    call = ToolCall("call-1", "first_tool", '{"value":1}')
    invalid = LLMResponse(
        text="",
        model="qwen3:8b",
        provider_response_id="response",
        provider_request_id=None,
        usage=TokenUsage(2, 1, 3),
        tool_calls=(call,),
        output_items=(
            {
                "type": "function_call",
                "call_id": "different-call-id",
                "name": "first_tool",
                "arguments": '{"value":1}',
            },
        ),
    )

    result = await build_runtime(SequenceRouter([invalid])).run(
        context=context(tools=("first_tool",)), request_id="request-1"
    )

    assert result.status == AgentStatus.FAILED
    assert result.error.code == "AGENT_PROVIDER_PROTOCOL_ERROR"  # type: ignore[union-attr]
    assert result.current_step == 1
