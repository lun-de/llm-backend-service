"""错误收集事件 API。

浏览器不直接持有错误收集系统的 MCP Token，而是通过本服务完成身份、权限
校验后，再由后端代理到 MCP。这样既复用现有的 MCP 契约，也避免把凭证暴露
给前端。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.response import success
from app.core.exceptions import AppError
from app.integrations.mcp.error_collection_client import ErrorCollectionMcpClient
from app.integrations.mcp.base_client import McpClientError
from app.security.context import SecurityContext
from app.security.dependencies import get_authorized_security_context
from app.services.oncall_report_service import OncallReportService

router = APIRouter(prefix="/error-collection", tags=["error-collection"])


class EventUpdateRequest(BaseModel):
    """事件更新请求；eventId 使用路径参数，避免客户端篡改目标事件。"""

    model_config = ConfigDict(extra="forbid")

    status: str = Field(min_length=1, max_length=32)
    assignee: str | None = Field(default=None, max_length=256)
    comment: str | None = Field(default=None, max_length=4_000)
    expected_version: int = Field(ge=0, alias="expectedVersion")
    operation_id: str = Field(min_length=1, max_length=256, alias="operationId")


class EventCloseRequest(BaseModel):
    """关闭请求；必须携带最新版本，防止覆盖其他值班人的更新。"""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=0, alias="expectedVersion")
    close_reason: str = Field(min_length=1, max_length=2_000, alias="closeReason")
    resolution: str = Field(min_length=1, max_length=4_000)
    evidence: str | None = Field(default=None, max_length=4_000)
    operation_id: str = Field(min_length=1, max_length=256, alias="operationId")


class ErrorReviewRequest(BaseModel):
    """错误签名人工审核请求。

    审核只允许明确的 ``IGNORE`` 或 ``ACTION_REQUIRED``，不会接受
    ``PENDING``，也不会由浏览器直接访问错误收集 MCP。
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    decision: str = Field(pattern="^(IGNORE|ACTION_REQUIRED)$")
    reason: str = Field(min_length=1, max_length=2_000)
    operation_id: str = Field(min_length=1, max_length=256, alias="operationId")


def _client(request: Request) -> ErrorCollectionMcpClient:
    client = getattr(request.app.state, "error_collection_client", None)
    if client is None:
        raise AppError(
            "ERROR_COLLECTION_DISABLED",
            "错误收集系统未启用或 MCP 未配置",
            status_code=503,
        )
    return client


def _require_permission(context: SecurityContext, permission: str) -> None:
    if permission not in context.permissions:
        raise AppError(
            "SECURITY_PERMISSION_DENIED",
            "当前用户没有执行该操作的权限",
            status_code=403,
            details={"required_permission": permission},
        )


def _mcp_error(exc: McpClientError) -> AppError:
    """把 MCP 错误转成不泄露 Token 的统一 API 错误。"""

    return AppError(
        f"ERROR_COLLECTION_{exc.code}",
        str(exc),
        status_code=502,
        details={"retryable": exc.retryable},
    )


def _items(value: Any) -> list[dict[str, Any]]:
    """兼容 MCP 返回 list 或 {items/events/content: list} 两种结构。"""

    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        for key in ("items", "events", "content"):
            nested = value.get(key)
            if isinstance(nested, list):
                return [item for item in nested if isinstance(item, dict)]
    return []


@router.get("/signatures/pending")
async def search_pending_signatures(
    request: Request,
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
    fingerprint: str | None = None,
    service: str | None = None,
    region: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200, alias="pageSize"),
) -> dict[str, Any]:
    """查询尚未人工审核的错误签名。

    ``PENDING`` 是错误签名的审核状态，不等同于业务事件状态；只有审核
    为 ``ACTION_REQUIRED`` 后，后续流程才会创建或推进事件。
    """

    _require_permission(security, "error:read")
    arguments = {
        "fingerprint": fingerprint,
        "service": service,
        "region": region,
        "reviewDecision": "PENDING",
        "page": page,
        "pageSize": page_size,
    }
    arguments = {key: value for key, value in arguments.items() if value not in (None, "")}
    try:
        result = await _client(request).error_search(**arguments)
    except McpClientError as exc:
        raise _mcp_error(exc) from exc
    items = _items(result)
    # error_search 的当前 MCP 契约返回分页 list，不返回 count；hasMore 让前端
    # 能识别是否还有下一页，同时保留本次真实返回数量。
    return success(
        {
            "items": items,
            "total": len(items),
            "page": page,
            "pageSize": page_size,
            "hasMore": len(items) >= page_size,
            "filters": arguments,
        }
    )


@router.post("/signatures/{signature_id}/review")
async def review_signature(
    signature_id: str,
    payload: ErrorReviewRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
) -> dict[str, Any]:
    """记录人工审核决策，并返回错误收集系统的结构化结果。"""

    _require_permission(security, "error:review")
    try:
        result = await _client(request).error_review(
            signature_id=signature_id,
            decision=payload.decision,
            reason=payload.reason,
            operation_id=payload.operation_id,
        )
    except McpClientError as exc:
        raise _mcp_error(exc) from exc
    return success(result)


@router.get("/events/unresolved")
async def search_unresolved_events(
    request: Request,
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
    statuses: Annotated[list[str] | None, Query()] = None,
    region: str | None = None,
    service: str | None = None,
    severity: str | None = None,
    assignee: str | None = None,
    keyword: str | None = None,
    report_as_of: datetime | None = Query(default=None, alias="reportAsOf"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200, alias="pageSize"),
) -> dict[str, Any]:
    """查询 OPEN、IN_PROGRESS、REOPENED 事件，供前端和日报共用。"""

    _require_permission(security, "event:read")
    arguments = {
        "statuses": statuses or ["OPEN", "IN_PROGRESS", "REOPENED"],
        "region": region,
        "service": service,
        "severity": severity,
        "assignee": assignee,
        "keyword": keyword,
        "reportAsOf": report_as_of.isoformat() if report_as_of else None,
        "page": page,
        "pageSize": page_size,
    }
    arguments = {key: value for key, value in arguments.items() if value not in (None, "")}
    try:
        result = await _client(request).event_search_unresolved(**arguments)
    except McpClientError as exc:
        raise _mcp_error(exc) from exc
    items = _items(result)
    total = result.get("total") if isinstance(result, dict) else None
    return success(
        {
            "items": items,
            "total": total if isinstance(total, int) else len(items),
            "page": page,
            "pageSize": page_size,
            "filters": arguments,
        }
    )


@router.get("/events/completed")
async def search_completed_events(
    request: Request,
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
    statuses: Annotated[list[str] | None, Query()] = None,
    region: str | None = None,
    service: str | None = None,
    severity: str | None = None,
    assignee: str | None = None,
    keyword: str | None = None,
    report_as_of: datetime | None = Query(default=None, alias="reportAsOf"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200, alias="pageSize"),
) -> dict[str, Any]:
    """查询已完成事件；完成状态仅允许 RESOLVED、CLOSED。"""

    _require_permission(security, "event:read")
    arguments = {
        "statuses": statuses or ["RESOLVED", "CLOSED"],
        "region": region,
        "service": service,
        "severity": severity,
        "assignee": assignee,
        "keyword": keyword,
        "reportAsOf": report_as_of.isoformat() if report_as_of else None,
        "page": page,
        "pageSize": page_size,
    }
    arguments = {key: value for key, value in arguments.items() if value not in (None, "")}
    try:
        result = await _client(request).event_search_completed(**arguments)
    except McpClientError as exc:
        raise _mcp_error(exc) from exc
    items = _items(result)
    total = result.get("total") if isinstance(result, dict) else None
    return success({
        "items": items,
        "total": total if isinstance(total, int) else len(items),
        "page": page,
        "pageSize": page_size,
        "filters": arguments,
    })


@router.get("/events/{event_id}")
async def get_event(
    event_id: str,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
) -> dict[str, Any]:
    """读取明确事件的详情、处理历史和并发版本。"""

    _require_permission(security, "event:read")
    try:
        result = await _client(request).event_get(event_id)
    except McpClientError as exc:
        raise _mcp_error(exc) from exc
    return success(result)


@router.get("/reports/daily")
async def get_daily_report(
    request: Request,
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
    report_as_of: datetime | None = Query(default=None, alias="reportAsOf"),
) -> dict[str, Any]:
    """预览值班日报；内容同时包含未完成和已完成事件。"""

    _require_permission(security, "event:read")
    try:
        report = await OncallReportService(
            _client(request),
            max_events=200,
        ).build_daily_report(report_as_of=report_as_of)
    except McpClientError as exc:
        raise _mcp_error(exc) from exc
    return success({
        "markdown": report,
        "reportAsOf": (report_as_of.isoformat() if report_as_of else None),
    })


@router.patch("/events/{event_id}")
async def update_event(
    event_id: str,
    payload: EventUpdateRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
) -> dict[str, Any]:
    """更新事件状态、负责人或进展，版本冲突时原样返回错误。"""

    _require_permission(security, "event:update")
    arguments = payload.model_dump(mode="json", by_alias=True, exclude_none=True)
    arguments["eventId"] = event_id
    try:
        result = await _client(request).event_update(**arguments)
    except McpClientError as exc:
        raise _mcp_error(exc) from exc
    return success(result)


@router.post("/events/{event_id}/close")
async def close_event(
    event_id: str,
    payload: EventCloseRequest,
    request: Request,
    security: Annotated[SecurityContext, Depends(get_authorized_security_context)],
) -> dict[str, Any]:
    """关闭明确事件；关闭是高风险操作，权限和版本由 MCP 服务再次校验。"""

    _require_permission(security, "event:close")
    arguments = payload.model_dump(mode="json", by_alias=True, exclude_none=True)
    arguments["eventId"] = event_id
    try:
        result = await _client(request).event_close(**arguments)
    except McpClientError as exc:
        raise _mcp_error(exc) from exc
    return success(result)
