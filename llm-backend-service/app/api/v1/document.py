"""Document Controller：上传文件不会在 Controller 中解析。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.response import success
from app.security.context import SecurityContext
from app.security.dependencies import get_authorized_security_context as get_security_context
from app.db.session import get_db_session
from app.rag.services.document_ingestion_service import DocumentIngestionService

router = APIRouter(tags=["documents"])


def get_document_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> DocumentIngestionService:
    return DocumentIngestionService(
        session,
        request.app.state.settings,
        embedding_service=request.app.state.embedding_service,
    )


@router.post(
    "/knowledge-bases/{knowledge_base_id}/documents", status_code=status.HTTP_201_CREATED
)
async def upload_document(
    knowledge_base_id: UUID,
    file: Annotated[UploadFile, File(description="PDF, Markdown or UTF-8 TXT document")],
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[DocumentIngestionService, Depends(get_document_service)],
) -> dict:
    item = await service.upload(
        knowledge_base_id=knowledge_base_id, owner_id=security.user_id,
        tenant_id=security.tenant_id, permissions=security.permissions, upload=file
    )
    return success(item.model_dump(mode="json"))


@router.get("/knowledge-bases/{knowledge_base_id}/documents")
async def list_documents(
    knowledge_base_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[DocumentIngestionService, Depends(get_document_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    result = await service.list(
        knowledge_base_id=knowledge_base_id, owner_id=security.user_id,
        tenant_id=security.tenant_id, permissions=security.permissions, limit=limit, offset=offset
    )
    return success(result.model_dump(mode="json"))


@router.get("/documents/{document_id}")
async def get_document(
    document_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[DocumentIngestionService, Depends(get_document_service)],
) -> dict:
    item = await service.get(
        document_id=document_id, owner_id=security.user_id, tenant_id=security.tenant_id, permissions=security.permissions
    )
    return success(item.model_dump(mode="json"))


@router.get("/documents/{document_id}/chunks")
async def list_document_chunks(
    document_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[DocumentIngestionService, Depends(get_document_service)],
) -> dict:
    """按稳定 chunk_index 返回当前用户文档；API 不暴露内部向量。"""

    result = await service.list_chunks(
        document_id=document_id, owner_id=security.user_id, tenant_id=security.tenant_id, permissions=security.permissions
    )
    return success(result.model_dump(mode="json"))


@router.delete("/documents/{document_id}")
async def delete_document(
    document_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[DocumentIngestionService, Depends(get_document_service)],
) -> dict:
    await service.delete(
        document_id=document_id, owner_id=security.user_id, tenant_id=security.tenant_id, permissions=security.permissions
    )
    return success({"deleted": True, "document_id": str(document_id)})


@router.post("/documents/{document_id}/reprocess")
async def reprocess_document(
    document_id: UUID,
    security: Annotated[SecurityContext, Depends(get_security_context)],
    service: Annotated[DocumentIngestionService, Depends(get_document_service)],
) -> dict:
    item = await service.reprocess(
        document_id=document_id, owner_id=security.user_id, tenant_id=security.tenant_id, permissions=security.permissions
    )
    return success(item.model_dump(mode="json"))
