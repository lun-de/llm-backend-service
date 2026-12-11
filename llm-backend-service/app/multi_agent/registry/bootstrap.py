"""内建 Agent Schema 与 Definition 的启动期装配。"""

from app.multi_agent.core import (
    AgentDefinition,
    AgentErrorMessagePayload,
    AgentMetadata,
    AgentWorkRequest,
    AgentWorkResult,
)
from app.multi_agent.registry.registry import AgentRegistry
from app.multi_agent.registry.schema_registry import AgentSchemaRegistry
from app.tools.registry import ToolRegistry

WORK_REQUEST_SCHEMA = "multi_agent.work_request.v1"
WORK_RESULT_SCHEMA = "multi_agent.work_result.v1"
ERROR_MESSAGE_SCHEMA = "multi_agent.error.v1"


def build_agent_registry(tool_registry: ToolRegistry) -> AgentRegistry:
    """构建、校验并冻结进程级 Agent Registry。

    这些 Definition 只描述能力和安全上限。Phase 13.7 的 Runtime Adapter 才会根据
    Delegation Task 创建实际 Agent Instance 和 Agent Execution。
    """

    schemas = AgentSchemaRegistry()
    schemas.register(WORK_REQUEST_SCHEMA, AgentWorkRequest)
    schemas.register(WORK_RESULT_SCHEMA, AgentWorkResult)
    schemas.register(ERROR_MESSAGE_SCHEMA, AgentErrorMessagePayload)

    registry = AgentRegistry(schemas, tool_registry=tool_registry)
    registry.register(
        AgentDefinition(
            agent_id="supervisor",
            version="1.0",
            agent_name="协作监督 Agent",
            description="分析协作目标、选择能力并控制协作终止",
            role="supervisor",
            capabilities=frozenset({"supervision"}),
            input_schema=WORK_REQUEST_SCHEMA,
            output_schema=WORK_RESULT_SCHEMA,
            max_execution_time=180,
            max_steps=6,
            max_tool_calls=0,
            metadata=AgentMetadata(tags=frozenset({"orchestration"})),
        ),
        default=True,
    )
    registry.register(
        AgentDefinition(
            agent_id="planner",
            version="1.0",
            agent_name="任务规划 Agent",
            description="把复杂目标拆分为经过服务端校验的任务 DAG",
            role="planner",
            capabilities=frozenset({"planning"}),
            input_schema=WORK_REQUEST_SCHEMA,
            output_schema=WORK_RESULT_SCHEMA,
            max_execution_time=180,
            max_steps=6,
            max_tool_calls=0,
            metadata=AgentMetadata(tags=frozenset({"planning"})),
        ),
        default=True,
    )
    registry.register(
        AgentDefinition(
            agent_id="knowledge_researcher",
            version="1.0",
            agent_name="知识研究 Agent",
            description="通过授权知识检索工具提取事实、证据和引用",
            role="researcher",
            capabilities=frozenset({"research", "knowledge_retrieval"}),
            input_schema=WORK_REQUEST_SCHEMA,
            output_schema=WORK_RESULT_SCHEMA,
            max_execution_time=300,
            max_steps=10,
            max_tool_calls=12,
            allowed_tools=frozenset({"knowledge_search"}),
            metadata=AgentMetadata(tags=frozenset({"rag", "evidence"})),
        ),
        default=True,
    )
    registry.register(
        AgentDefinition(
            agent_id="data_analysis_agent",
            version="1.0",
            agent_name="数据分析 Agent",
            description="执行数据质量、异常和分布分析",
            role="data_analyst",
            capabilities=frozenset({"data_analysis"}),
            input_schema=WORK_REQUEST_SCHEMA,
            output_schema=WORK_RESULT_SCHEMA,
            max_execution_time=300,
            max_steps=10,
            max_tool_calls=0,
            metadata=AgentMetadata(tags=frozenset({"data", "quality"})),
        ),
        default=True,
    )
    registry.register(
        AgentDefinition(
            agent_id="reconciliation_analyst",
            version="1.0",
            agent_name="对账分析 Agent",
            description="分析结构化账务事实并生成带证据的差异说明",
            role="analyst",
            capabilities=frozenset({"analysis", "reconciliation"}),
            input_schema=WORK_REQUEST_SCHEMA,
            output_schema=WORK_RESULT_SCHEMA,
            max_execution_time=300,
            max_steps=12,
            max_tool_calls=15,
            allowed_tools=frozenset(
                {
                    "query_order_count",
                    "query_order_amount",
                    "query_reconciliation_status",
                }
            ),
            enable_planning=True,
            metadata=AgentMetadata(tags=frozenset({"reconciliation", "analysis"})),
        ),
        default=True,
    )
    registry.register(
        AgentDefinition(
            agent_id="report_agent",
            version="1.0",
            agent_name="对账报告 Agent",
            description="汇总经过校验的子任务结果并生成结构化报告",
            role="reporter",
            capabilities=frozenset({"report_generation"}),
            input_schema=WORK_REQUEST_SCHEMA,
            output_schema=WORK_RESULT_SCHEMA,
            max_execution_time=240,
            max_steps=8,
            max_tool_calls=0,
            metadata=AgentMetadata(tags=frozenset({"report"})),
        ),
        default=True,
    )
    registry.register(
        AgentDefinition(
            agent_id="result_reviewer",
            version="1.0",
            agent_name="结果审查 Agent",
            description="依据完成标准检查结果完整性、一致性、引用和风险",
            role="reviewer",
            capabilities=frozenset({"quality_assurance", "review"}),
            input_schema=WORK_REQUEST_SCHEMA,
            output_schema=WORK_RESULT_SCHEMA,
            max_execution_time=180,
            max_steps=6,
            max_tool_calls=0,
            allowed_tools=frozenset(),
            metadata=AgentMetadata(tags=frozenset({"review", "safety"})),
        ),
        default=True,
    )
    registry.freeze()
    return registry
