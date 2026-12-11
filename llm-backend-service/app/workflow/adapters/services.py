"""复用已有 Service/Runtime 的适配器；不复制底层业务逻辑。"""

from typing import Any
from uuid import UUID

from app.agent import AgentConfig, AgentContext, AgentRuntime
from app.llm.model_router import ModelRouter
from app.llm.types import GenerationRequest, ToolCall
from app.memory.retrieval.schemas import MemoryRetrievalQuery
from app.rag.services.knowledge_search_service import KnowledgeSearchService
from app.tools.executor import ToolExecutor
from app.tools.types import ToolExecutionContext


class LLMWorkflowAdapter:
    def __init__(self, router: ModelRouter, *, model: str) -> None:
        self.router = router
        self.model = model

    async def analyze(self, prompt: str) -> dict[str, Any]:
        response = await self.router.generate(
            GenerationRequest(model=self.model, input=prompt),
            scenario="workflow_analysis",
        )
        return {"text": response.text, "model": response.model}


class AgentWorkflowAdapter:
    def __init__(self, runtime: AgentRuntime, *, config: AgentConfig | None = None) -> None:
        self.runtime = runtime
        self.config = config or AgentConfig()

    async def analyze(self, *, user_id: str, request_id: str, prompt: str) -> dict[str, Any]:
        result = await self.runtime.run(
            context=AgentContext(user_id=user_id, original_input=prompt),
            config=self.config,
            request_id=request_id,
        )
        return result.model_dump(mode="json")


class ToolWorkflowAdapter:
    def __init__(self, executor: ToolExecutor, allowed_names: set[str]) -> None:
        self.executor = executor
        self.allowed_names = frozenset(allowed_names)

    async def execute(
        self, *, call: ToolCall, user_id: str, workflow_id: UUID, request_id: str
    ) -> dict[str, Any]:
        result = await self.executor.execute(
            call,
            context=ToolExecutionContext(
                user_id=user_id, task_id=workflow_id, request_id=request_id
            ),
            allowed_names=set(self.allowed_names),
        )
        return {
            "success": result.success,
            "output": result.output,
            "error_code": result.error_code,
            "retryable": result.retryable,
        }


class RAGWorkflowAdapter:
    def __init__(self, service: KnowledgeSearchService) -> None:
        self.service = service

    async def search(
        self, *, user_id: str, knowledge_base_id: UUID, query: str, top_k: int = 5
    ) -> dict[str, Any]:
        return await self.service.search(
            owner_id=user_id,
            knowledge_base_id=knowledge_base_id,
            query=query,
            top_k=top_k,
        )


class MemoryWorkflowAdapter:
    def __init__(self, retriever: Any) -> None:
        self.retriever = retriever

    async def search(self, request: MemoryRetrievalQuery) -> dict[str, Any]:
        result = await self.retriever.retrieve(request)
        return result.model_dump(mode="json")

    async def search_text(
        self, *, user_id: str, request_id: str, query: str, top_k: int = 5
    ) -> dict[str, Any]:
        return await self.search(
            MemoryRetrievalQuery(
                user_id=user_id,
                request_id=request_id,
                query=query,
                top_k=top_k,
            )
        )
