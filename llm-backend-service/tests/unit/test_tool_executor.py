import asyncio
import json
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from app.llm.types import ToolCall
from app.tools.executor import ToolExecutor
from app.tools.registry import ToolRegistry
from app.tools.types import (
    ToolContext,
    ToolDefinition,
    ToolExecutionPolicy,
    ToolPermissionContext,
    ToolSideEffect,
)


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: int


def executor(
    handler,
    *,
    allowed_user_ids=None,
    permission_policy=None,
    timeout=0.1,
    concurrency_safe=False,
    max_concurrency=4,
    max_result_bytes=256 * 1024,
    sensitive_fields=frozenset(),
) -> ToolExecutor:
    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            name="lookup",
            description="查询",
            arguments_model=Arguments,
            handler=handler,
            allowed_user_ids=allowed_user_ids,
            permission_policy=permission_policy,
            concurrency_safe=concurrency_safe,
            sensitive_fields=sensitive_fields,
        )
    )
    return ToolExecutor(
        registry,
        policy=ToolExecutionPolicy(
            timeout_seconds=timeout,
            max_concurrency=max_concurrency,
            max_result_bytes=max_result_bytes,
        ),
    )


def call(arguments: str = '{"value":1}') -> ToolCall:
    return ToolCall(call_id="call-1", name="lookup", arguments=arguments)


def context(user_id: str = "user-a") -> ToolContext:
    return ToolContext(user_id=user_id, conversation_id=uuid4())


async def test_executor_validates_json_whitelist_and_user_permission() -> None:
    async def handler(arguments, tool_context):
        return {"value": arguments.value}

    runner = executor(handler, allowed_user_ids=frozenset({"user-a"}))
    invalid_json = await runner.execute(call("{"), context=context(), allowed_names={"lookup"})
    invalid_value = await runner.execute(
        call('{"value":"bad"}'), context=context(), allowed_names={"lookup"}
    )
    denied_name = await runner.execute(call(), context=context(), allowed_names=set())
    denied_user = await runner.execute(
        call(), context=context("user-b"), allowed_names={"lookup"}
    )
    missing = await runner.execute(
        ToolCall("missing", "unknown", "{}"),
        context=context(),
        allowed_names={"unknown"},
    )

    assert invalid_json.error_code == "TOOL_VALIDATION_ERROR"
    assert invalid_value.error_code == "TOOL_VALIDATION_ERROR"
    assert denied_name.error_code == "TOOL_PERMISSION_DENIED"
    assert denied_user.error_code == "TOOL_PERMISSION_DENIED"
    assert missing.error_code == "TOOL_NOT_FOUND"


async def test_executor_enforces_registry_dynamic_policy_fail_closed() -> None:
    class OwnerPolicy:
        def is_allowed(self, permission: ToolPermissionContext) -> bool:
            return permission.user_id == "user-a"

    class BrokenPolicy:
        def is_allowed(self, permission: ToolPermissionContext) -> bool:
            raise RuntimeError("permission system unavailable")

    async def handler(arguments, tool_context):
        return {"value": arguments.value}

    allowed = await executor(handler, permission_policy=OwnerPolicy()).execute(
        call(), context=context("user-a"), allowed_names={"lookup"}
    )
    denied = await executor(handler, permission_policy=OwnerPolicy()).execute(
        call(), context=context("user-b"), allowed_names={"lookup"}
    )
    broken = await executor(handler, permission_policy=BrokenPolicy()).execute(
        call(), context=context("user-a"), allowed_names={"lookup"}
    )

    assert allowed.success is True
    assert denied.error_code == "TOOL_PERMISSION_DENIED"
    assert broken.error_code == "TOOL_PERMISSION_DENIED"


async def test_executor_handles_timeout_exception_and_model_output() -> None:
    async def slow(arguments, tool_context):
        await asyncio.sleep(0.05)

    async def broken(arguments, tool_context):
        raise RuntimeError("database password must not escape")

    timed_out = await executor(slow, timeout=0.001).execute(
        call(), context=context(), allowed_names={"lookup"}
    )
    failed_runner = executor(broken)
    failed = await failed_runner.execute(call(), context=context(), allowed_names={"lookup"})

    assert timed_out.error_code == "TOOL_TIMEOUT"
    assert failed.error_code == "TOOL_EXECUTION_ERROR"
    assert "password" not in (failed.error_message or "")
    assert json.loads(failed_runner.model_output(failed))["ok"] is False


async def test_executor_runs_multiple_calls_concurrently_and_preserves_order() -> None:
    active = 0
    maximum = 0

    async def handler(arguments, tool_context):
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        await asyncio.sleep(0.01)
        active -= 1
        return arguments.value

    runner = executor(handler, concurrency_safe=True)
    results = await runner.execute_many(
        [
            ToolCall(call_id="one", name="lookup", arguments='{"value":1}'),
            ToolCall(call_id="two", name="lookup", arguments='{"value":2}'),
        ],
        context=context(),
        allowed_names={"lookup"},
    )

    assert maximum == 2
    assert [item.call_id for item in results] == ["one", "two"]
    assert [item.output for item in results] == [1, 2]


async def test_executor_records_duration_redacts_nested_values_and_limits_size() -> None:
    async def sensitive(arguments, tool_context):
        await asyncio.sleep(0.001)
        return {
            "password": "database-password",
            "nested": [{"customer_secret": "private", "value": arguments.value}],
        }

    runner = executor(
        sensitive,
        sensitive_fields=frozenset({"customer_secret"}),
    )
    result = await runner.execute(call(), context=context(), allowed_names={"lookup"})

    assert result.success is True
    assert result.output == {
        "password": "***",
        "nested": [{"customer_secret": "***", "value": 1}],
    }
    assert result.execution_time_ms > 0
    assert result.tool_call_id == "call-1"
    assert result.tool_name == "lookup"
    assert result.data == result.output
    assert result.to_standard_dict()["tool_call_id"] == "call-1"
    assert result.to_standard_dict()["error"] is None

    too_large = await executor(
        sensitive,
        max_result_bytes=10,
    ).execute(call(), context=context(), allowed_names={"lookup"})
    assert too_large.error_code == "TOOL_RESULT_TOO_LARGE"
    assert too_large.output is None


async def test_executor_uses_conservative_serial_fallback_and_concurrency_limit() -> None:
    active = 0
    maximum = 0

    async def handler(arguments, tool_context):
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        await asyncio.sleep(0.005)
        active -= 1
        return arguments.value

    calls = [
        ToolCall(str(index), "lookup", f'{{"value":{index}}}')
        for index in range(4)
    ]
    serial = executor(handler, concurrency_safe=False)
    serial_results = await serial.execute_many(
        calls,
        context=context(),
        allowed_names={"lookup"},
    )
    assert maximum == 1
    assert [result.output for result in serial_results] == [0, 1, 2, 3]

    active = 0
    maximum = 0
    concurrent = executor(handler, concurrency_safe=True, max_concurrency=2)
    concurrent_results = await concurrent.execute_many(
        calls,
        context=context(),
        allowed_names={"lookup"},
    )
    assert maximum == 2
    assert [result.output for result in concurrent_results] == [0, 1, 2, 3]


async def test_executor_preserves_partial_success_and_error_retryability() -> None:
    async def handler(arguments, tool_context):
        if arguments.value == 2:
            raise RuntimeError("internal credential must not escape")
        return arguments.value

    runner = executor(handler, concurrency_safe=True)
    results = await runner.execute_many(
        [
            ToolCall("success", "lookup", '{"value":1}'),
            ToolCall("failure", "lookup", '{"value":2}'),
        ],
        context=context(),
        allowed_names={"lookup"},
    )

    assert results[0].success is True
    assert results[0].output == 1
    assert results[1].error_code == "TOOL_EXECUTION_ERROR"
    assert results[1].retryable is True
    assert "credential" not in (results[1].error_message or "")
    assert results[1].error == {
        "code": "TOOL_EXECUTION_ERROR",
        "message": "Tool execution failed: lookup",
        "retryable": True,
    }


async def test_executor_rejects_oversized_batch_without_running_handlers() -> None:
    invoked = False

    async def handler(arguments, tool_context):
        nonlocal invoked
        invoked = True
        return arguments.value

    runner = executor(handler)
    runner.policy = ToolExecutionPolicy(
        timeout_seconds=0.1,
        max_concurrency=1,
        max_batch_calls=1,
    )
    results = await runner.execute_many(
        [call(), call()],
        context=context(),
        allowed_names={"lookup"},
    )

    assert invoked is False
    assert [result.error_code for result in results] == [
        "TOOL_CALL_LIMIT_EXCEEDED",
        "TOOL_CALL_LIMIT_EXCEEDED",
    ]


async def test_non_idempotent_tool_is_never_concurrent() -> None:
    active = 0
    maximum = 0

    async def handler(arguments, tool_context):
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        await asyncio.sleep(0.002)
        active -= 1

    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            name="lookup",
            description="写入数据",
            arguments_model=Arguments,
            handler=handler,
            concurrency_safe=True,
            side_effect=ToolSideEffect.NON_IDEMPOTENT_WRITE,
        )
    )
    runner = ToolExecutor(registry, timeout_seconds=0.1)
    await runner.execute_many(
        [call(), call()],
        context=context(),
        allowed_names={"lookup"},
    )

    assert maximum == 1
