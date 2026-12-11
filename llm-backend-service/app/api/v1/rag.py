"""Phase 9.7 无状态 RAG 普通问答与 SSE Controller。"""

import json
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.response import success
from app.security.context import SecurityContext
from app.security.dependencies import get_authorized_security_context as get_security_context
from app.db.session import get_db_session
from app.llm.factory import get_model_router
from app.llm.model_router import ModelRouter
from app.rag.retrieval.service import RetrievalService
from app.rag.evaluation.dataset import EvaluationDatasetLoader
from app.rag.evaluation.service import RAGEvaluationService
from app.rag.service import RAGService, RAGStreamEvent
from app.rag.vector_store.pgvector import PgVectorStore
from app.repositories.knowledge_base_repository import KnowledgeBaseRepository
from app.schemas.rag import RAGAutoChatRequest, RAGChatRequest
from app.schemas.evaluation import RAGEvaluationRequest

router = APIRouter(prefix="/rag", tags=["rag"])


def get_rag_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    model_router: Annotated[ModelRouter, Depends(get_model_router)],
) -> RAGService:
    retrieval = RetrievalService(
        KnowledgeBaseRepository(session),
        request.app.state.embedding_service,
        PgVectorStore(session),
        request.app.state.settings,
        request.app.state.metrics,
        request.app.state.reranker,
    )
    return RAGService(
        session=session,
        router=model_router,
        retrieval=retrieval,
        prompt_builder=request.app.state.rag_prompt_builder,
        settings=request.app.state.settings,
        metrics=request.app.state.metrics,
    )


def get_rag_evaluation_service(
    request: Request,
    rag_service: Annotated[RAGService, Depends(get_rag_service)],
) -> RAGEvaluationService:
    """复用线上 RAG/检索服务，并只允许从配置目录加载命名数据集。"""

    settings = request.app.state.settings
    return RAGEvaluationService(
        rag=rag_service,
        datasets=EvaluationDatasetLoader(settings.rag_evaluation_dataset_root),
        settings=settings,
    )


def encode_sse(event: RAGStreamEvent) -> str:
    data = json.dumps(event.data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event.event}\ndata: {data}\n\n"


@router.post("/chat")
async def rag_chat(
    payload: RAGChatRequest,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[RAGService, Depends(get_rag_service)],
) -> dict:
    result = await service.ask(
        user_id=security.user_id, tenant_id=security.tenant_id, permissions=security.permissions, request=payload
    )
    return success(result.model_dump(mode="json"))


@router.post("/auto-chat")
async def rag_auto_chat(
    payload: RAGAutoChatRequest,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[RAGService, Depends(get_rag_service)],
) -> dict:
    """不要求前端指定知识库，自动检索当前用户全部知识库并生成回答。"""

    result = await service.auto_ask(
        user_id=security.user_id, tenant_id=security.tenant_id, permissions=security.permissions, request=payload
    )
    return success(result.model_dump(mode="json"))


@router.post("/chat/stream")
async def rag_chat_stream(
    payload: RAGChatRequest,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[RAGService, Depends(get_rag_service)],
) -> StreamingResponse:
    events = await service.stream(
        user_id=security.user_id, tenant_id=security.tenant_id, permissions=security.permissions, request=payload
    )

    async def body() -> AsyncIterator[str]:
        async for event in events:
            yield encode_sse(event)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/evaluation")
async def evaluate_rag(
    payload: RAGEvaluationRequest,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[RAGEvaluationService, Depends(get_rag_evaluation_service)],
) -> dict:
    """运行有上限的 RAG 评估；未配置真实 Judge 时只返回确定性指标。"""

    result = await service.run(
        user_id=security.user_id, tenant_id=security.tenant_id, request=payload
    )
    return success(result.model_dump(mode="json"))
