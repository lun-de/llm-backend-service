"""Agent 的基础声明与 Provider 请求构造。"""

from typing import Any

from app.agent.core import AgentConfig, AgentContext, AgentExecutionContext
from app.agent.strategies import ReActStrategy
from app.llm.types import GenerationRequest, InputItem


class BaseAgent:
    """可扩展 Agent 基类。

    Agent 负责声明业务身份和能力；ReAct 的 Prompt、Action/Observation 协议由
    可替换 Strategy 管理，避免把策略规则写死在 AgentExecutor 中。
    """

    name = "default_agent"
    instructions = (
        "你是一个受控的企业数据分析 Agent。需要外部事实时，只能调用后端提供的工具；"
        "不得虚构工具结果；信息充足后直接给出最终答案。"
    )
    allowed_tool_names: frozenset[str] | None = None
    supports_temperature = False
    max_output_tokens = 1_024

    def __init__(self, *, strategy: ReActStrategy | None = None) -> None:
        self.strategy = strategy or ReActStrategy()

    def resolve_allowed_tools(self, context: AgentContext) -> set[str]:
        """取请求上下文白名单和 Agent 白名单的交集。"""

        requested = set(context.allowed_tool_names)
        if self.allowed_tool_names is None:
            return requested
        return requested & set(self.allowed_tool_names)

    def build_generation_request(
        self,
        *,
        model: str,
        model_input: list[InputItem],
        tool_schemas: tuple[dict[str, Any], ...],
        config: AgentConfig,
        context: AgentContext,
        execution: AgentExecutionContext,
    ) -> GenerationRequest:
        """委托 Strategy 构造 Provider 请求。"""

        return self.strategy.build_generation_request(
            agent_name=self.name,
            base_instructions=self.instructions,
            supports_temperature=self.supports_temperature,
            max_output_tokens=self.max_output_tokens,
            model=model,
            model_input=model_input,
            tool_schemas=tool_schemas,
            config=config,
            context=context,
            execution=execution,
        )
