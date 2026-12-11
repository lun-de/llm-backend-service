"""Phase 9.5 只读向量检索 Controller。"""

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.response import success
from app.security.context import SecurityContext
from app.security.dependencies import get_authorized_security_context as get_security_context
from app.db.session import get_db_session
from app.rag.retrieval.service import RetrievalService
from app.rag.vector_store.base import VectorSearchFilter
from app.rag.vector_store.pgvector import PgVectorStore
from app.repositories.knowledge_base_repository import KnowledgeBaseRepository
from app.schemas.retrieval import (
    RetrievalItem,
    RetrievalSearchRequest,
    RetrievalSearchResponse,
)

router = APIRouter(tags=["retrieval"])


def get_retrieval_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> RetrievalService:
    """用请求级数据库 Session 组装检索服务，Reranker 复用应用级实例。"""

    return RetrievalService(
        KnowledgeBaseRepository(session),
        request.app.state.embedding_service,
        PgVectorStore(session),
        request.app.state.settings,
        request.app.state.metrics,
        request.app.state.reranker,
    )


@router.post("/retrieval/search")
async def search(
    request: Request,
    payload: RetrievalSearchRequest,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[RetrievalService, Depends(get_retrieval_service)],
) -> dict:
    """接收检索参数；缺省 top_k/threshold 使用部署配置默认值。"""

    metadata = payload.metadata_filter
    result = await service.search(
        owner_id=security.user_id,
        knowledge_base_id=payload.knowledge_base_id,
        query=payload.query,
        top_k=(
            payload.top_k
            if payload.top_k is not None
            else request.app.state.settings.rag_retrieval_default_top_k
        ),
        similarity_threshold=(
            payload.similarity_threshold
            if payload.similarity_threshold is not None
            else request.app.state.settings.rag_retrieval_default_similarity_threshold
        ),
        filters=VectorSearchFilter(
            document_ids=tuple(payload.document_ids),
            file_type=metadata.file_type,
            page_number=metadata.page_number,
            section=metadata.section,
        ),
        tenant_id=security.tenant_id,
        permissions=security.permissions,
    )
    response = RetrievalSearchResponse(
        results=[RetrievalItem(**asdict(item)) for item in result.results],
        query_model=result.query_model,
        embedding_ms=result.embedding_ms,
        vector_search_ms=result.vector_search_ms,
        rerank_ms=result.rerank_ms,
        retrieval_ms=result.retrieval_ms,
        rerank_applied=result.rerank_applied,
        rerank_status=result.rerank_status,
        rerank_provider=result.rerank_provider,
        rerank_model=result.rerank_model,
        applied_filters=result.applied_filters,
    )
    return success(response.model_dump(mode="json"))
