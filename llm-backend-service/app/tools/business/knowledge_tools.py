"""知识库检索工具：复用 Phase 9 真实检索链路和 owner 权限。"""

from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import Settings, get_settings
from app.core.exceptions import AppError
from app.db.session import SessionFactory
from app.embedding.factory import build_embedding_service
from app.rag.context.builder import RAGContextBuilder
from app.rag.rerank.factory import build_reranker
from app.rag.retrieval.service import RetrievalService
from app.rag.services.knowledge_search_service import KnowledgeSearchService
from app.rag.vector_store.pgvector import PgVectorStore
from app.repositories.knowledge_base_repository import KnowledgeBaseRepository
from app.tools.exceptions import ToolExecutionError, ToolPermissionError
from app.tools.types import BaseTool, ToolContext


class KnowledgeSearchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=10_000)
    # 不传时由后端自动遍历当前用户有权访问的全部知识库。
    # 这样自然语言 Agent 不需要用户先手工选择知识库，也不会把“没有指定
    # knowledge_base_id”误判成不能检索。
    knowledge_base_id: UUID | None = None
    top_k: int | None = Field(default=None, ge=1, le=100)
    similarity_threshold: float | None = Field(default=None, ge=-1.0, le=1.0)

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("query cannot be blank")
        return normalized


class KnowledgeSearchGateway(Protocol):
    async def search(
        self,
        *,
        owner_id: str,
        knowledge_base_id: UUID,
        query: str,
        top_k: int | None,
        similarity_threshold: float | None,
        tenant_id: str,
    ) -> dict[str, Any]: ...

    async def search_all(
        self,
        *,
        owner_id: str,
        query: str,
        top_k: int | None,
        similarity_threshold: float | None,
        tenant_id: str,
    ) -> dict[str, Any]: ...


class ProductionKnowledgeSearchGateway:
    """每次工具调用创建独立 Session，禁止并发工具共享 AsyncSession。"""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.timeout_seconds = self.settings.rag_embedding_timeout_seconds
        self.embedding_service = build_embedding_service(self.settings)
        self.reranker = build_reranker(self.settings)
        self.context_builder = RAGContextBuilder(
            excerpt_chars=self.settings.rag_context_excerpt_chars
        )

    async def search(
        self,
        *,
        owner_id: str,
        knowledge_base_id: UUID,
        query: str,
        top_k: int | None,
        similarity_threshold: float | None,
        tenant_id: str = "dev-tenant",
    ) -> dict[str, Any]:
        async with SessionFactory() as session:
            retrieval = RetrievalService(
                KnowledgeBaseRepository(session),
                self.embedding_service,
                PgVectorStore(session),
                self.settings,
                reranker=self.reranker,
            )
            service = KnowledgeSearchService(
                retrieval=retrieval,
                context_builder=self.context_builder,
                settings=self.settings,
            )
            return await service.search(
                owner_id=owner_id,
                knowledge_base_id=knowledge_base_id,
                query=query,
                top_k=top_k,
                similarity_threshold=similarity_threshold,
                tenant_id=tenant_id,
            )

    async def search_all(
        self,
        *,
        owner_id: str,
        query: str,
        top_k: int | None,
        similarity_threshold: float | None,
        tenant_id: str,
    ) -> dict[str, Any]:
        async with SessionFactory() as session:
            retrieval = RetrievalService(
                KnowledgeBaseRepository(session),
                self.embedding_service,
                PgVectorStore(session),
                self.settings,
                reranker=self.reranker,
            )
            service = KnowledgeSearchService(
                retrieval=retrieval,
                context_builder=self.context_builder,
                settings=self.settings,
            )
            return await service.search_all(
                owner_id=owner_id,
                query=query,
                top_k=top_k,
                similarity_threshold=similarity_threshold,
                tenant_id=tenant_id,
            )


class KnowledgeSearchTool(BaseTool):
    name = "knowledge_search"
    description = (
        "在当前用户拥有的知识库中检索业务规则、术语和内部文档，返回可引用的 S1/S2 来源。"
        "如果用户没有指定 knowledge_base_id，必须省略该字段，由后端自动检索当前用户的全部知识库。"
        "访问权限始终由后端当前用户决定。"
    )
    arguments_model = KnowledgeSearchArguments
    concurrency_safe = True
    tags = frozenset({"knowledge", "rag", "read-only"})

    def __init__(self, gateway: KnowledgeSearchGateway | None = None) -> None:
        self.gateway = gateway or ProductionKnowledgeSearchGateway()
        # 本地 Ollama 首次加载 Embedding 模型可能超过通用工具 5 秒默认值；
        # 真实 Gateway 使用 RAG Embedding 的受控超时，测试 Gateway 保持全局默认。
        self.timeout_seconds = getattr(self.gateway, "timeout_seconds", None)

    async def execute(
        self,
        arguments: BaseModel,
        context: ToolContext,
    ) -> Any:
        values = KnowledgeSearchArguments.model_validate(arguments)
        try:
            tenant_id = getattr(context.security_context, "tenant_id", "dev-tenant")
            if values.knowledge_base_id is None:
                return await self.gateway.search_all(
                    owner_id=context.user_id,
                    query=values.query,
                    top_k=values.top_k,
                    similarity_threshold=values.similarity_threshold,
                    tenant_id=tenant_id,
                )
            return await self.gateway.search(
                owner_id=context.user_id,
                knowledge_base_id=values.knowledge_base_id,
                query=values.query,
                top_k=values.top_k,
                similarity_threshold=values.similarity_threshold,
                tenant_id=tenant_id,
            )
        except AppError as exc:
            if exc.code == "KNOWLEDGE_BASE_NOT_FOUND":
                # 不区分“不存在”和“属于其他用户”，防止枚举知识库 ID。
                raise ToolPermissionError(
                    "Knowledge base is unavailable for the current user"
                ) from exc
            raise ToolExecutionError(
                f"Knowledge search failed: {exc.code}"
            ) from exc
