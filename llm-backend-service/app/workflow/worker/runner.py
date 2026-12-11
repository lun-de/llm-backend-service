"""Docker 独立 Workflow Worker 进程入口。"""

import asyncio
import os
import socket

from app.agent.factory import get_agent_runtime
from app.core.config import get_settings
from app.db.session import SessionFactory, close_database
from app.workflow.adapters import AgentWorkflowAdapter
from app.workflow.bootstrap import build_workflow_runtime
from app.workflow.reconciliation.sources import MockReconciliationSource
from app.workflow.worker import WorkflowWorker
from app.multi_agent.execution import MultiAgentRuntimeAdapter
from app.multi_agent.orchestrator import MultiAgentOrchestrator
from app.multi_agent.registry import build_agent_registry
from app.tools.factory import get_tool_registry


async def main() -> None:
    settings = get_settings()
    runtime = build_workflow_runtime(settings)
    await runtime.setup()
    agent_runtime = get_agent_runtime()
    multi_agent_registry = build_agent_registry(get_tool_registry())
    worker = WorkflowWorker(
        engine=runtime.engine,
        session_factory=SessionFactory,
        worker_id=f"{socket.gethostname()}-{os.getpid()}",
        services={
            "agent_adapter": AgentWorkflowAdapter(agent_runtime),
            "multi_agent_orchestrator": MultiAgentOrchestrator(
                session_factory=SessionFactory,
                registry=multi_agent_registry,
                runtime_adapter=MultiAgentRuntimeAdapter(agent_runtime),
            ),
            "reconciliation_sources": {
                # 仅用于本地综合验收，输出会明确携带 data_source=mock。
                "mock": MockReconciliationSource(
                    [
                        {"record_id": "demo-1", "amount": 100, "system": "ledger"},
                        {"record_id": "demo-1", "amount": 100, "system": "payment"},
                    ]
                )
            },
        },
        poll_seconds=settings.workflow_worker_poll_seconds,
        lease_seconds=settings.workflow_worker_lease_seconds,
        heartbeat_seconds=settings.workflow_worker_heartbeat_seconds,
        max_concurrency=settings.workflow_max_concurrent_tasks,
    )
    try:
        await worker.serve()
    finally:
        await worker.close()
        await runtime.close()
        await close_database()


if __name__ == "__main__":
    asyncio.run(main())
