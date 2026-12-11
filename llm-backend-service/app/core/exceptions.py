"""应用异常与统一 FastAPI 异常处理，防止内部错误信息泄露给客户端。"""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.request_context import request_id_context

logger = logging.getLogger(__name__)


class AppError(Exception):
    """允许安全暴露给客户端的业务异常基类。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


def _error_payload(
    code: str,
    message: str,
    details: Any = None,
    *,
    request_id: str | None = None,
) -> dict[str, Any]:
    return {
        "request_id": request_id if request_id is not None else request_id_context.get(),
        "error": {"code": code, "message": message, "details": details or {}},
    }


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None) or request_id_context.get()


def register_exception_handlers(app: FastAPI) -> None:
    """注册业务异常、参数校验异常和未知异常的统一响应格式。"""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(
                exc.code, exc.message, exc.details, request_id=_request_id(request)
            ),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # 模型级校验的 ctx 可能包含 ValueError 等 Python 对象；先经过 FastAPI
        # 编码器转换，避免本应返回 422 的非法请求在 JSON 序列化时升级成 500。
        validation_details = jsonable_encoder(exc.errors())
        return JSONResponse(
            status_code=422,
            content=_error_payload(
                "VALIDATION_ERROR",
                "Request validation failed",
                validation_details,
                request_id=_request_id(request),
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # 完整堆栈只进入服务端日志，响应中始终使用固定安全文案。
        request_id = _request_id(request)
        token = request_id_context.set(request_id)
        try:
            logger.exception(
                "unexpected_request_error",
                extra={"fields": {"method": request.method, "path": request.url.path}},
            )
        finally:
            request_id_context.reset(token)
        return JSONResponse(
            status_code=500,
            content=_error_payload(
                "INTERNAL_ERROR", "An unexpected error occurred", request_id=request_id
            ),
        )
