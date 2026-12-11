"""基于 Provider Function Calling 的受控 ReAct 策略。"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.agent.core import AgentConfig, AgentContext, AgentExecutionContext
from app.agent.prompts import AgentPromptManager
from app.llm.types import (
    GenerationRequest,
    InputItem,
    LLMResponse,
    ToolCall,
)
from app.tools.types import ToolExecutionResult


class ReActDecisionType(StrEnum):
    """一次模型响应对 Agent Loop 表达的三种可控决策。"""

    ACTION = "action"
    FINAL_ANSWER = "final_answer"
    INVALID = "invalid"


@dataclass(frozen=True, slots=True)
class ReActDecision:
    """ReActStrategy 对 Provider 响应的解释结果。"""

    type: ReActDecisionType
    tool_calls: tuple[ToolCall, ...] = ()
    final_answer: str | None = None
    error_code: str | None = None


class ReActStrategy:
    """把 Prompt、Action 判定和 Observation 构造集中在一个策略中。"""

    def __init__(self, prompt_manager: AgentPromptManager | None = None) -> None:
        self.prompt_manager = prompt_manager or AgentPromptManager()

    def build_generation_request(
        self,
        *,
        agent_name: str,
        base_instructions: str,
        supports_temperature: bool,
        max_output_tokens: int,
        model: str,
        model_input: list[InputItem],
        tool_schemas: tuple[dict[str, Any], ...],
        config: AgentConfig,
        context: AgentContext,
        execution: AgentExecutionContext,
    ) -> GenerationRequest:
        """使用统一安全 Prompt 构造 Provider 无关的 Function Calling 请求。"""

        instructions = self.prompt_manager.build_react_instructions(
            base_instructions=base_instructions,
            tools_available=bool(tool_schemas),
        )
        return GenerationRequest(
            model=model,
            input=model_input,
            instructions=instructions,
            temperature=(config.temperature if supports_temperature else None),
            max_output_tokens=max_output_tokens,
            metadata={
                "agent": agent_name,
                "agent_strategy": "react",
                "prompt_version": self.prompt_manager.VERSION,
                "task_id": str(execution.task_id),
                "request_id": execution.request_id,
                # metadata 只记录布尔事实，不复制客户端提供的任意 metadata。
                "conversation_attached": str(context.conversation_id is not None).lower(),
            },
            tools=tool_schemas,
            tool_choice="auto" if tool_schemas else None,
            parallel_tool_calls=True if tool_schemas else None,
        )

    @staticmethod
    def interpret_response(response: LLMResponse) -> ReActDecision:
        """将响应解释为 Action、Final Answer 或安全失败。"""

        if not response.tool_calls:
            answer = response.text.strip()
            if answer:
                return ReActDecision(
                    type=ReActDecisionType.FINAL_ANSWER,
                    final_answer=answer,
                )
            return ReActDecision(
                type=ReActDecisionType.INVALID,
                error_code="AGENT_EMPTY_MODEL_RESPONSE",
            )

        call_ids = [call.call_id for call in response.tool_calls]
        if any(not call.call_id or not call.name for call in response.tool_calls):
            return ReActDecision(
                type=ReActDecisionType.INVALID,
                error_code="AGENT_INVALID_TOOL_CALL",
            )
        if len(set(call_ids)) != len(call_ids):
            return ReActDecision(
                type=ReActDecisionType.INVALID,
                error_code="AGENT_DUPLICATE_TOOL_CALL_ID",
            )
        if not response.output_items:
            return ReActDecision(
                type=ReActDecisionType.INVALID,
                error_code="AGENT_PROVIDER_PROTOCOL_ERROR",
            )
        output_call_ids = [
            str(item.get("call_id", ""))
            for item in response.output_items
            if item.get("type") == "function_call"
        ]
        if output_call_ids != call_ids:
            return ReActDecision(
                type=ReActDecisionType.INVALID,
                error_code="AGENT_PROVIDER_PROTOCOL_ERROR",
            )
        return ReActDecision(
            type=ReActDecisionType.ACTION,
            tool_calls=response.tool_calls,
        )

    @staticmethod
    def build_observations(
        results: tuple[ToolExecutionResult, ...],
        *,
        encode_output: Callable[[ToolExecutionResult], str],
    ) -> list[dict[str, Any]]:
        """按原始 call ID 构造 Provider 要求的 Observation 输入项。"""

        return [
            {
                "type": "function_call_output",
                "call_id": result.call_id,
                "output": encode_output(result),
            }
            for result in results
        ]

    def thinking_summary(self, step_number: int) -> str:
        return self.prompt_manager.thinking_summary(step_number)
