"""工具执行器：JSON 解析、Pydantic 校验、权限、超时和异常隔离。"""

import asyncio
import inspect
import json
import time
from collections.abc import Iterable
from dataclasses import replace
from typing import Any

from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError

from app.llm.types import ToolCall
from app.tools.exceptions import (
    ToolError,
    ToolCallLimitError,
    ToolExecutionError,
    ToolExternalServiceError,
    ToolNotFoundError,
    ToolPermissionError,
    ToolResultTooLargeError,
    ToolTimeoutError,
    ToolValidationError,
)
from app.tools.registry import ToolRegistry
from app.tools.types import (
    ToolContext,
    ToolExecutionPolicy,
    ToolExecutionResult,
    ToolPermissionContext,
    ToolSideEffect,
)
from app.security.tools import ToolSecurityGuard


class ToolExecutor:
    """只执行 Registry 中的后端函数，绝不执行模型生成的代码或 SQL。"""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        timeout_seconds: float | None = None,
        policy: ToolExecutionPolicy | None = None,
        max_concurrency: int | None = None,
        security_guard: ToolSecurityGuard | None = None,
    ) -> None:
        self.registry = registry
        resolved = policy or ToolExecutionPolicy()
        if timeout_seconds is not None:
            resolved = replace(resolved, timeout_seconds=timeout_seconds)
        if max_concurrency is not None:
            resolved = replace(resolved, max_concurrency=max_concurrency)
        self.policy = resolved
        # 兼容 Phase 5 可能读取此公开属性的调用方。
        self.timeout_seconds = resolved.timeout_seconds
        self._semaphore = asyncio.Semaphore(resolved.max_concurrency)
        self.security_guard = security_guard or ToolSecurityGuard()

    async def execute(
        self,
        call: ToolCall,
        *,
        context: ToolContext,
        allowed_names: set[str],
    ) -> ToolExecutionResult:
        """安全执行单个工具，并把所有预期失败转换为结构化结果。"""

        started = time.perf_counter()
        try:
            self._check_cancelled(context)
            if call.name not in allowed_names:
                raise ToolPermissionError(f"Tool is not allowed: {call.name}")
            tool = self.registry.get(call.name)
            try:
                permitted = tool.is_allowed(
                    ToolPermissionContext(
                        user_id=context.user_id,
                        conversation_id=context.conversation_id,
                        task_id=context.task_id,
                        roles=context.roles,
                    )
                )
            except Exception:
                permitted = False
            if not permitted:
                raise ToolPermissionError(f"User cannot execute tool: {call.name}")
            try:
                raw_arguments = json.loads(call.arguments)
            except json.JSONDecodeError as exc:
                raise ToolValidationError("Tool arguments are not valid JSON") from exc
            if not isinstance(raw_arguments, dict):
                raise ToolValidationError("Tool arguments must be a JSON object")
            try:
                arguments = tool.arguments_model.model_validate(raw_arguments)
            except ValidationError as exc:
                # Pydantic 错误可能包含用户提交的敏感原值，不向模型回传原始详情。
                raise ToolValidationError("Tool arguments failed validation") from exc

            self.security_guard.validate_call(
                tool=tool,
                arguments=arguments.model_dump(mode="json"),
                context=context,
            )

            try:
                timeout_seconds = tool.timeout_seconds or self.policy.timeout_seconds
                async with self._semaphore:
                    self._check_cancelled(context)
                    async with asyncio.timeout(timeout_seconds):
                        value = tool.handler(arguments, context)
                        if inspect.isawaitable(value):
                            value = await value
            except TimeoutError as exc:
                raise ToolTimeoutError(f"Tool timed out: {call.name}") from exc
            except ToolError:
                raise
            except Exception as exc:
                raise ToolExecutionError(f"Tool execution failed: {call.name}") from exc
            try:
                encoded = jsonable_encoder(value)
                output = self._redact(
                    encoded,
                    self.policy.sensitive_fields | tool.sensitive_fields,
                )
                output = self.security_guard.sanitize_output(tool=tool, value=output)
                max_result_bytes = tool.max_result_bytes or self.policy.max_result_bytes
                if self._json_size(output) > max_result_bytes:
                    raise ToolResultTooLargeError(
                        f"Tool result exceeded the size limit: {call.name}"
                    )
            except ToolError:
                raise
            except Exception as exc:
                raise ToolExecutionError(
                    f"Tool result could not be serialized: {call.name}"
                ) from exc
            return ToolExecutionResult(
                call_id=call.call_id,
                name=call.name,
                success=True,
                output=output,
                execution_time_ms=self._elapsed_ms(started),
                result_summary=f"工具 {call.name} 执行成功",
            )
        except asyncio.CancelledError:
            # 取消属于任务控制流，不能伪装成普通工具失败。
            raise
        except ToolError as exc:
            return ToolExecutionResult(
                call_id=call.call_id,
                name=call.name,
                success=False,
                error_code=exc.code,
                error_message=str(exc),
                execution_time_ms=self._elapsed_ms(started),
                result_summary=f"工具 {call.name} 执行失败",
                retryable=isinstance(exc, (ToolTimeoutError, ToolExecutionError))
                and not isinstance(exc, ToolExternalServiceError),
            )

    async def execute_many(
        self,
        calls: Iterable[ToolCall],
        *,
        context: ToolContext,
        allowed_names: set[str],
    ) -> tuple[ToolExecutionResult, ...]:
        """执行一批工具；仅显式声明资源隔离安全的工具才允许并发。"""

        call_list = tuple(calls)
        if len(call_list) > self.policy.max_batch_calls:
            error = ToolCallLimitError(
                f"Tool batch exceeded the call limit: {self.policy.max_batch_calls}"
            )
            return tuple(
                ToolExecutionResult(
                    call_id=call.call_id,
                    name=call.name,
                    success=False,
                    error_code=error.code,
                    error_message=str(error),
                    result_summary=f"工具 {call.name} 执行失败",
                )
                for call in call_list
            )
        if self._can_run_concurrently(call_list):
            # gather 保持输入顺序；execute 会把每个调用的预期失败转换为独立结果，
            # 因而某个工具失败不会丢失其他工具的成功结果。
            return tuple(
                await asyncio.gather(
                    *(
                        self.execute(
                            call,
                            context=context,
                            allowed_names=allowed_names,
                        )
                        for call in call_list
                    )
                )
            )
        return tuple(
            [
                await self.execute(
                    call,
                    context=context,
                    allowed_names=allowed_names,
                )
                for call in call_list
            ]
        )

    @staticmethod
    def model_output(result: ToolExecutionResult) -> str:
        """把结果编码为 function_call_output 所需的 JSON 字符串。"""

        payload: dict[str, Any] = {"ok": result.success}
        if result.success:
            payload["result"] = result.output
        else:
            payload["error"] = {
                "code": result.error_code,
                "message": result.error_message,
                "retryable": result.retryable,
            }
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    def _can_run_concurrently(self, calls: tuple[ToolCall, ...]) -> bool:
        """并发是显式 opt-in；数据库工具必须保证每次调用使用独立 Session。"""

        if len(calls) < 2:
            return False
        try:
            return all(
                tool.concurrency_safe
                and tool.side_effect is not ToolSideEffect.NON_IDEMPOTENT_WRITE
                for call in calls
                for tool in (self.registry.get(call.name),)
            )
        except ToolNotFoundError:
            return False

    @staticmethod
    def _check_cancelled(context: ToolContext) -> None:
        token = context.cancellation_token
        if token is not None and bool(getattr(token, "is_cancelled", False)):
            raise asyncio.CancelledError

    @classmethod
    def _redact(cls, value: Any, sensitive_fields: frozenset[str]) -> Any:
        normalized = {field.casefold() for field in sensitive_fields}
        if isinstance(value, dict):
            return {
                key: (
                    "***"
                    if isinstance(key, str) and key.casefold() in normalized
                    else cls._redact(item, sensitive_fields)
                )
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [cls._redact(item, sensitive_fields) for item in value]
        return value

    @staticmethod
    def _json_size(value: Any) -> int:
        return len(
            json.dumps(
                value,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )

    @staticmethod
    def _elapsed_ms(started: float) -> float:
        return max(0.0, (time.perf_counter() - started) * 1000)
