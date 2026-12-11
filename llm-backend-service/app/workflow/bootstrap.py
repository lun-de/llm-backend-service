"""进程级 Workflow Registry、Checkpointer 与 Engine 组装。"""

from dataclasses import dataclass

from app.core.config import Settings
from app.workflow.checkpoint.base import WorkflowCheckpointer
from app.workflow.checkpoint.memory import InMemoryWorkflowCheckpointer
from app.workflow.engine import GraphCompiler, GraphRegistry, WorkflowDefinition, WorkflowEngine
from app.workflow.reconciliation import build_reconciliation_graph
from app.multi_agent.graphs import build_multi_agent_supervisor_graph


@dataclass(slots=True)
class WorkflowRuntime:
    registry: GraphRegistry
    checkpointer: WorkflowCheckpointer
    recursion_limit: int
    _engine: WorkflowEngine | None = None

    @property
    def engine(self) -> WorkflowEngine:
        if self._engine is None:
            raise RuntimeError("Workflow runtime has not been set up")
        return self._engine

    async def setup(self) -> None:
        await self.checkpointer.setup()
        compiler = GraphCompiler(self.registry, checkpointer=self.checkpointer.saver)
        self._engine = WorkflowEngine(compiler, recursion_limit=self.recursion_limit)
        self._engine.compiler.compile_all()

    async def close(self) -> None:
        await self.checkpointer.close()


def build_workflow_runtime(settings: Settings) -> WorkflowRuntime:
    registry = GraphRegistry()
    registry.register(
        WorkflowDefinition(
            name="reconciliation",
            version="1.0",
            description="企业数据对账、风险判断与人工审批工作流",
            builder=build_reconciliation_graph,
        ),
        default=True,
    )
    registry.register(
        WorkflowDefinition(
            name="multi_agent_reconciliation",
            version="1.0",
            description="Supervisor、并行专家、聚合、审查与人工审批的多智能体对账工作流",
            builder=build_multi_agent_supervisor_graph,
        ),
        default=True,
    )
    registry.freeze()
    if settings.workflow_checkpoint_backend == "postgres":
        # 延迟导入，开发/单测的内存模式不要求宿主机预装 libpq。
        from app.workflow.checkpoint.postgres import PostgresWorkflowCheckpointer

        checkpointer: WorkflowCheckpointer = PostgresWorkflowCheckpointer(
            settings.workflow_psycopg_url,
            min_size=settings.workflow_checkpoint_pool_min_size,
            max_size=settings.workflow_checkpoint_pool_max_size,
        )
    else:
        checkpointer = InMemoryWorkflowCheckpointer()
    return WorkflowRuntime(
        registry=registry,
        checkpointer=checkpointer,
        recursion_limit=settings.workflow_recursion_limit,
    )
