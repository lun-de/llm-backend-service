"""统一成功响应格式，自动附带当前请求的 request_id。"""

from typing import Any

from app.core.request_context import request_id_context


def success(data: Any, *, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """构造 `{request_id, data, meta}` 成功响应信封。"""

    return {"request_id": request_id_context.get(), "data": data, "meta": meta or {}}
