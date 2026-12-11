"""Memory Controller：只处理 HTTP 契约、认证身份和依赖组装。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.response import success
from app.security.context import SecurityContext
from app.security.dependencies import get_authorized_security_context as get_security_context
from app.db.session import get_db_session
from app.memory.extraction.factory import get_memory_extractor
from app.memory.management import MemoryManager
from app.memory.retrieval import MemoryRetriever
from app.memory.storage import MemoryEmbeddingService
from app.schemas.memory import (
    MemoryClearRequest,
    MemoryCreateRequest,
    MemoryDeleteRequest,
    MemoryExtractRequest,
    MemorySearchRequest,
    MemorySettingRequest,
    MemoryUpdateRequest,
)
from app.memory.core import MemoryScope, MemoryStatus, MemoryType
from app.services.memory_extraction_service import MemoryExtractionService
from app.services.memory_service import MemoryService

router = APIRouter(prefix="/memories", tags=["memories"])


def get_memory_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    security: Annotated[SecurityContext, Depends(get_security_context)],
) -> MemoryService:
    """复用应用级 Embedding 连接池，数据库组件绑定当前请求 Session。"""

    settings = request.app.state.settings
    embedding = MemoryEmbeddingService(
        request.app.state.embedding_service,
        provider_name=settings.rag_embedding_provider,
    )
    manager = MemoryManager(
        session, embedding, settings, tenant_id=security.tenant_id
    )
    retriever = MemoryRetriever(session, embedding, settings)
    extraction = MemoryExtractionService(
        session=session,
        extractor=get_memory_extractor(),
        settings=settings,
    )
    return MemoryService(
        session=session,
        settings=settings,
        manager=manager,
        retriever=retriever,
        extraction=extraction,
    )


def _request_id(request: Request) -> str:
    return str(request.state.request_id)


@router.post("/extract")
async def extract_memories(
    payload: MemoryExtractRequest,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> dict:
    result = await service.extract(
        user_id=security.user_id,
        conversation_id=payload.conversation_id,
        model=payload.model,
    )
    return success(result.model_dump(mode="json"))


@router.post("/search")
async def search_memories(
    payload: MemorySearchRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> dict:
    result = await service.search(
        user_id=security.user_id,
        tenant_id=security.tenant_id,
        request_id=_request_id(request),
        payload=payload,
    )
    return success(result.model_dump(mode="json"))


@router.get("/settings")
async def get_memory_settings(
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> dict:
    result = await service.get_settings(security.user_id)
    return success(result.model_dump(mode="json"))


@router.post("/settings")
async def update_memory_settings(
    payload: MemorySettingRequest,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> dict:
    result = await service.update_settings(user_id=security.user_id, payload=payload)
    return success(result.model_dump(mode="json"))


@router.post("/clear")
async def clear_memories(
    payload: MemoryClearRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> dict:
    count = await service.clear(
        user_id=security.user_id,
        request_id=_request_id(request),
        memory_scope=payload.memory_scope,
        conversation_id=payload.conversation_id,
    )
    return success({"cleared_count": count})


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_memory(
    payload: MemoryCreateRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> dict:
    result = await service.create(
        user_id=security.user_id,
        request_id=_request_id(request),
        payload=payload,
    )
    return success(result.model_dump(mode="json"))


@router.get("")
async def list_memories(
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MemoryService, Depends(get_memory_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    memory_status: MemoryStatus = MemoryStatus.ACTIVE,
    memory_type: MemoryType | None = None,
    memory_scope: MemoryScope | None = None,
) -> dict:
    items = await service.list(
        user_id=security.user_id,
        limit=limit,
        offset=offset,
        status=memory_status,
        memory_type=memory_type,
        memory_scope=memory_scope,
    )
    return success(
        {
            "items": [item.model_dump(mode="json") for item in items],
            "limit": limit,
            "offset": offset,
        }
    )


@router.get("/{memory_id}")
async def get_memory(
    memory_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> dict:
    result = await service.get(memory_id=memory_id, user_id=security.user_id)
    return success(result.model_dump(mode="json"))


@router.get("/{memory_id}/audit")
async def get_memory_audit(
    memory_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> dict:
    items = await service.audit(memory_id=memory_id, user_id=security.user_id)
    return success([item.model_dump(mode="json") for item in items])


@router.patch("/{memory_id}")
async def update_memory(
    memory_id: UUID,
    payload: MemoryUpdateRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> dict:
    result = await service.update(
        memory_id=memory_id,
        user_id=security.user_id,
        request_id=_request_id(request),
        payload=payload,
    )
    return success(result.model_dump(mode="json"))


@router.delete("/{memory_id}")
async def delete_memory(
    memory_id: UUID,
    payload: MemoryDeleteRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[MemoryService, Depends(get_memory_service)],
) -> dict:
    result = await service.delete(
        memory_id=memory_id,
        user_id=security.user_id,
        request_id=_request_id(request),
        expected_version=payload.expected_version,
    )
    return success(result.model_dump(mode="json"))
