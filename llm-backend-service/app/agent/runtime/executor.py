"""Provider Function Calling 驱动的受控 Agent Loop。"""

import asyncio
from collections.abc import Callable
from dataclasses import replace

from app.agent.core import (
    AgentContext,
    AgentError,
    AgentExecutionContext,
    AgentMessage,
    AgentMessageKind,
    AgentState,
    AgentStateMachine,
    AgentStatus,
    AgentToolResult,
    AgentUsage,
    attach_tool_citations,
    prefer_direct_definition_answer,
)
from app.agent.runtime.base import BaseAgent
from app.agent.runtime.controller import CancellationToken
from app.agent.strategies import ReActDecisionType
from app.llm.exceptions import ProviderError
from app.llm.model_router import ModelRouter
from app.llm.types import InputItem, LLMResponse
from app.tools.executor import ToolExecutor
from app.tools.registry import ToolRegistry
from app.tools.types import (
    ToolContext,
    ToolExecutionResult,
    ToolPermissionContext,
)

StateObserver = Callable[[AgentState], None]


class AgentExecutor:
    """执行模型决策 -> 工具 Observation -> 再决策的 Agent Loop。"""

    def __init__(
        self,
        *,
        router: ModelRouter,
        registry: ToolRegistry,
        tool_executor: ToolExecutor,
    ) -> None:
        self.router = router
        self.registry = registry
        self.tool_executor = tool_executor

    async def execute(
        self,
        *,
        agent: BaseAgent,
        context: AgentContext,
        execution: AgentExecutionContext,
        initial_state: AgentState,
        cancellation: CancellationToken,
        state_observer: StateObserver,
    ) -> AgentState:
        state = initial_state
        state_observer(state)
        requested_names = agent.resolve_allowed_tools(context)
        permission_context = ToolPermissionContext(
            user_id=context.user_id,
            conversation_id=context.conversation_id,
            task_id=execution.task_id,
        )
        available_tools = self.registry.list_tools(
            permission_context,
            requested_names,
        )
        # 把动态权限后的最终集合继续传给 ToolExecutor，模型即使伪造隐藏工具名
        # 也会被现有 Executor 的 allowed_names 检查拒绝。
        allowed_names = {tool.name for tool in available_tools}
        schemas = self.registry.get_schemas(permission_context, allowed_names)
        model_input = self._initial_model_input(context)
        model = self.router.select_model(
            scenario="agent", requested_model=execution.config.model
        )
        generation = agent.build_generation_request(
            model=model,
            model_input=model_input,
            tool_schemas=schemas,
            config=execution.config,
            context=context,
            execution=execution,
        )

        try:
            while True:
                self._check_cancelled(cancellation)
                if state.current_step >= execution.config.max_steps:
                    return self._fail(
                        state,
                        execution,
                        code="AGENT_MAX_STEPS_EXCEEDED",
                        message="Agent exceeded the configured step limit",
                        state_observer=state_observer,
                    )

                state = AgentStateMachine.record_thinking(
                    state,
                    request_id=execution.request_id,
                    summary=agent.strategy.thinking_summary(state.current_step + 1),
                )
                state_observer(state)
                response = await self.router.generate(
                    replace(generation, input=model_input),
                    scenario="agent",
                    requested_model=execution.config.model,
                )
                self._check_cancelled(cancellation)

                # 模型调用已经真实发生，因此即使后续发现协议响应非法，也必须先记录
                # 步骤和 Usage，避免审计数据把失败调用误记为“从未发生”。
                provider_messages = self._provider_messages(response)
                state = AgentStateMachine.record_model_step(
                    state,
                    request_id=execution.request_id,
                    messages=provider_messages,
                    usage=AgentUsage(
                        input_tokens=response.usage.input_tokens,
                        output_tokens=response.usage.output_tokens,
                        total_tokens=response.usage.total_tokens,
                    ),
                )
                state_observer(state)

                decision = agent.strategy.interpret_response(response)
                if decision.type == ReActDecisionType.INVALID:
                    return self._fail(
                        state,
                        execution,
                        code=decision.error_code or "AGENT_INVALID_MODEL_RESPONSE",
                        message="Model returned an invalid Agent response",
                        state_observer=state_observer,
                    )

                if decision.type == ReActDecisionType.FINAL_ANSWER:
                    final_answer = prefer_direct_definition_answer(
                        decision.final_answer or "", state.tool_results
                    )
                    final_answer = attach_tool_citations(final_answer, state.tool_results)
                    state = AgentStateMachine.complete(
                        state,
                        request_id=execution.request_id,
                        final_answer=final_answer,
                    )
                    state_observer(state)
                    return state

                if (
                    state.tool_call_count + len(decision.tool_calls)
                    > execution.config.max_tool_calls
                ):
                    return self._fail(
                        state,
                        execution,
                        code="AGENT_MAX_TOOL_CALLS_EXCEEDED",
                        message="Agent exceeded the configured tool call limit",
                        state_observer=state_observer,
                    )

                for call in decision.tool_calls:
                    state = AgentStateMachine.record_tool_call_started(
                        state,
                        request_id=execution.request_id,
                        tool_call_id=call.call_id,
                        tool_name=call.name,
                    )
                    state_observer(state)

                results = await self.tool_executor.execute_many(
                    decision.tool_calls,
                    context=ToolContext(
                        user_id=context.user_id,
                        conversation_id=context.conversation_id,
                        task_id=execution.task_id,
                        request_id=execution.request_id,
                        current_step=state.current_step,
                        original_input=context.original_input,
                        cancellation_token=cancellation,
                        security_context=execution.security_context,
                    ),
                    allowed_names=allowed_names,
                )
                self._check_cancelled(cancellation)
                agent_results = tuple(self._agent_tool_result(item) for item in results)
                function_outputs = agent.strategy.build_observations(
                    results,
                    encode_output=self.tool_executor.model_output,
                )
                output_messages = tuple(
                    AgentMessage(
                        kind=AgentMessageKind.TOOL_OUTPUT,
                        payload=item,
                    )
                    for item in function_outputs
                )
                state = AgentStateMachine.record_tool_results(
                    state,
                    request_id=execution.request_id,
                    results=agent_results,
                    messages=output_messages,
                )
                state_observer(state)
                # Provider output 必须先于对应 function_call_output，保持 Responses 协议顺序。
                model_input = [
                    *model_input,
                    *response.output_items,
                    *function_outputs,
                ]
        except asyncio.CancelledError:
            raise
        except ProviderError as error:
            return self._fail(
                state,
                execution,
                code=error.code,
                message="Model provider could not complete the Agent request",
                retryable=error.retryable,
                state_observer=state_observer,
            )
        except Exception:
            # 不把内部异常和敏感信息写入 State/Event；日志接入在后续工程阶段完成。
            return self._fail(
                state,
                execution,
                code="AGENT_EXECUTION_ERROR",
                message="Agent execution failed",
                state_observer=state_observer,
            )

    @staticmethod
    def _initial_model_input(context: AgentContext) -> list[InputItem]:
        items: list[InputItem] = []
        for message in context.conversation_history:
            if message.payload is not None:
                items.append(dict(message.payload))
            elif message.content is not None:
                items.append(
                    {"role": message.role or "user", "content": message.content}
                )
        items.append({"role": "user", "content": context.original_input})
        return items

    @staticmethod
    def _provider_messages(response: LLMResponse) -> tuple[AgentMessage, ...]:
        if response.output_items:
            return tuple(
                AgentMessage(kind=AgentMessageKind.PROVIDER_OUTPUT, payload=item)
                for item in response.output_items
            )
        if response.text.strip():
            return (
                AgentMessage(
                    kind=AgentMessageKind.PROVIDER_OUTPUT,
                    role="assistant",
                    content=response.text,
                ),
            )
        return ()

    @staticmethod
    def _agent_tool_result(result: ToolExecutionResult) -> AgentToolResult:
        error = None
        if not result.success:
            error = AgentError(
                code=result.error_code or "TOOL_ERROR",
                message=result.error_message or "Tool execution failed",
                retryable=result.retryable,
            )
        return AgentToolResult(
            tool_call_id=result.call_id,
            tool_name=result.name,
            success=result.success,
            data=result.output if result.success else None,
            error=error,
            execution_time_ms=result.execution_time_ms,
            result_summary=result.result_summary or (
                f"工具 {result.name} 执行完成"
                if result.success
                else f"工具 {result.name} 执行失败"
            ),
        )

    @staticmethod
    def _check_cancelled(cancellation: CancellationToken) -> None:
        if cancellation.is_cancelled:
            raise asyncio.CancelledError

    @staticmethod
    def _fail(
        state: AgentState,
        execution: AgentExecutionContext,
        *,
        code: str,
        message: str,
        state_observer: StateObserver,
        retryable: bool = False,
    ) -> AgentState:
        if state.execution_status != AgentStatus.RUNNING:
            return state
        failed = AgentStateMachine.fail(
            state,
            request_id=execution.request_id,
            error=AgentError(code=code, message=message, retryable=retryable),
        )
        state_observer(failed)
        return failed
