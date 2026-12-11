"""请求级上下文：用 ContextVar 在异步调用链中安全传递 request_id。"""

from contextvars import ContextVar

# ContextVar 会跟随当前 asyncio Task，不会把并发请求的 ID 串在一起。
request_id_context: ContextVar[str | None] = ContextVar("request_id", default=None)
