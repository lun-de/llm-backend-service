"""Delegation Task 到既有 AgentRuntime 的唯一适配层。"""

import json
from dataclasses import dataclass
from uuid import UUID

from app.agent import AgentConfig, AgentContext, AgentRuntime, AgentStatus, AgentUsage
from app.multi_agent.core import AgentDefinition, AgentLocalContext, AgentWorkResult
from app.multi_agent.reconciliation import DeterministicReconciliationService


@dataclass(frozen=True, slots=True)
class AgentExecutionOutcome:
    """不同执行策略统一返回的结构化结果和 Usage。"""

    result: AgentWorkResult
    agent_task_id: UUID | None
    usage: AgentUsage
    tool_call_count: int
    llm_calls: int


class MultiAgentRuntimeAdapter:
    def __init__(
        self,
        runtime: AgentRuntime,
        *,
        reconciliation: DeterministicReconciliationService | None = None,
    ) -> None:
        self.runtime = runtime
        self.reconciliation = reconciliation or DeterministicReconciliationService()

    async def execute(
        self,
        *,
        definition: AgentDefinition,
        context: AgentLocalContext,
        request_id: str,
    ) -> AgentExecutionOutcome:
        business_input = context.input_payload.get("input_data", {})
        if definition.agent_id == "reconciliation_analyst" and "records" in business_input:
            data = self.reconciliation.reconcile(business_input)
            return AgentExecutionOutcome(
                result=AgentWorkResult(
                    summary=(
                        f"确定性对账完成：匹配 {data['matched_count']} 个业务键，"
                        f"发现 {data['difference_count']} 个差异。"
                    ),
                    structured_data=data,
                ),
                agent_task_id=None,
                usage=AgentUsage(),
                tool_call_count=0,
                llm_calls=0,
            )
        if definition.agent_id == "data_analysis_agent" and "records" in business_input:
            data = self.reconciliation.analyze_quality(business_input)
            return AgentExecutionOutcome(
                result=AgentWorkResult(
                    summary=(
                        f"数据质量分析完成：{data['record_count']} 条记录，"
                        f"{data['invalid_count']} 个无效项。"
                    ),
                    structured_data=data,
                ),
                agent_task_id=None,
                usage=AgentUsage(),
                tool_call_count=0,
                llm_calls=0,
            )
        prompt = "\n".join(
            (
                f"角色：{definition.role}",
                f"任务目标：{context.objective}",
                "结构化输入：" + json.dumps(context.input_payload, ensure_ascii=False),
                "依赖任务结果：" + json.dumps(context.dependency_results, ensure_ascii=False),
                "请返回可公开的结论、结构化事实和证据；不要输出隐藏推理。",
            )
        )
        result = await self.runtime.run(
            context=AgentContext(
                user_id=context.user_id,
                original_input=prompt,
                allowed_tool_names=context.allowed_tools,
                metadata={
                    "collaboration_id": str(context.collaboration_id),
                    "delegation_task_id": str(context.task_id),
                    "agent_id": definition.agent_id,
                },
            ),
            config=AgentConfig(
                max_steps=definition.max_steps,
                max_tool_calls=max(1, definition.max_tool_calls),
                timeout_seconds=definition.max_execution_time,
                enable_planning=definition.enable_planning,
                model=definition.model,
                temperature=definition.temperature,
            ),
            request_id=request_id,
            security_context=context.security_context,
        )
        if result.status != AgentStatus.COMPLETED or not result.final_answer:
            message = result.error.message if result.error else "Agent execution was cancelled"
            raise RuntimeError(message)
        structured = AgentWorkResult(
            summary=result.final_answer,
            # 执行身份保存在 Execution 结构化列中，不混入业务字段参与冲突比较。
            structured_data={},
            citations=[],
        )
        return AgentExecutionOutcome(
            result=structured,
            agent_task_id=result.task_id,
            usage=result.usage,
            tool_call_count=result.tool_call_count,
            llm_calls=1,
        )
