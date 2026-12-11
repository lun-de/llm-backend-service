"""结构化 Multi-Agent Planner 与 DAG 校验入口。"""

from app.multi_agent.core import DelegationPlan, DelegationTaskSpec


class MultiAgentPlanner:
    """生成企业对账 V1 的确定性骨架计划。

    LLM 后续可以提出候选计划，但最终必须转成同一 `DelegationPlan` 并经过这里的
    DAG、Capability 和预算校验，不能直接执行自然语言步骤。
    """

    def plan(self, *, goal: str, input_payload: dict) -> DelegationPlan:
        tasks: list[DelegationTaskSpec] = []
        if input_payload.get("records") or input_payload.get("sources"):
            tasks.append(
                DelegationTaskSpec(
                    task_key="data_analysis",
                    title="数据质量与异常分析",
                    objective=f"分析输入数据质量、异常和分布，为目标提供事实：{goal}",
                    capability="data_analysis",
                    input=input_payload,
                    priority=10,
                )
            )
        tasks.append(
            DelegationTaskSpec(
                task_key="reconciliation",
                title="确定性数据对账",
                objective=f"调用授权服务完成数据匹配、金额差异统计并保留证据：{goal}",
                capability="reconciliation",
                input=input_payload,
                priority=20,
            )
        )
        if input_payload.get("knowledge_base_id"):
            tasks.append(
                DelegationTaskSpec(
                    task_key="knowledge",
                    title="检索对账规则和历史案例",
                    objective=f"检索与目标相关的规则、案例和依据：{goal}",
                    capability="knowledge_retrieval",
                    input=input_payload,
                    priority=10,
                )
            )
        # 汇总与审查由 Graph 的专用节点执行，避免把尚未聚合的数据提前交给
        # Report/Reviewer。证据任务之间没有依赖，可安全使用 Send 并行 fan-out。
        return DelegationPlan(
            tasks=tasks,
            completion_criteria=[
                "所有必需任务具有结构化终态",
                "金额与匹配结果来自确定性服务或工具",
                "无法解决的冲突被显式返回",
            ],
        )
