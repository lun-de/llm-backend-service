"""HTTP 工程化中间件：追踪、超时、限流、并发保护、日志和指标。"""

import asyncio
import json
import logging
import time
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings
from app.core.monitoring import MetricsRegistry
from app.core.rate_limit import RedisRateLimiter
from app.core.request_context import request_id_context

logger = logging.getLogger(__name__)

_PROTECTION_EXEMPT_PATHS = {
    "/metrics",
    "/api/v1/health",
    "/api/v1/health/live",
    "/api/v1/health/ready",
}
_TIMEOUT_EXEMPT_PATHS = {
    "/api/v1/chat/stream",
    # Agent 自身由 ExecutionController 的 deadline 约束；SSE 生命周期不能被普通
    # HTTP 超时截断，普通 Run 也必须有机会把超时终态安全持久化后再返回。
    "/api/v1/agents/run",
    "/api/v1/agents/run/stream",
}


def _is_timeout_exempt_path(path: str) -> bool:
    """判断是否属于由业务层自行控制时限的长任务接口。

    文档上传/重处理会同步执行解析、切分和本地 Embedding；其耗时取决于
    文档大小与 Ollama 推理速度，不能被通用 120 秒 HTTP 超时提前取消。
    Nginx 已为 /api/ 代理配置 3600 秒读取超时，API 这里保持一致。
    """

    if path in _TIMEOUT_EXEMPT_PATHS:
        return True
    if path.startswith("/api/v1/knowledge-bases/") and path.endswith("/documents"):
        return True
    if path.startswith("/api/v1/documents/") and path.endswith("/reprocess"):
        return True
    return False


class RequestContextMiddleware:
    """在完整 ASGI 响应生命周期内实施工程化保护并传播 request_id。"""

    def __init__(
        self,
        app: ASGIApp,
        *,
        settings: Settings | None = None,
        rate_limiter: RedisRateLimiter | None = None,
        metrics: MetricsRegistry | None = None,
    ) -> None:
        self.app = app
        self.settings = settings
        self.rate_limiter = rate_limiter
        self.metrics = metrics
        self._semaphore = (
            asyncio.Semaphore(settings.request_max_concurrency) if settings else None
        )

    @staticmethod
    def _identity(scope: Scope, headers: Headers) -> str:
        """优先按开发用户限流，未携带身份时退回客户端 IP。"""

        user_id = (headers.get("X-User-ID") or "").strip()
        client = scope.get("client")
        ip = client[0] if client else "unknown"
        return f"user:{user_id}" if user_id else f"ip:{ip}"

    @staticmethod
    async def _send_error(
        send: Send,
        *,
        status: int,
        code: str,
        message: str,
        request_id: str,
        headers: list[tuple[bytes, bytes]] | None = None,
    ) -> None:
        body = json.dumps(
            {
                "request_id": request_id,
                "error": {"code": code, "message": message, "details": {}},
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
        response_headers = [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"content-length", str(len(body)).encode()),
        ]
        response_headers.extend(headers or [])
        await send({"type": "http.response.start", "status": status, "headers": response_headers})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        request_id = headers.get("X-Request-ID") or str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        token = request_id_context.set(request_id)
        started = time.perf_counter()
        method = scope.get("method", "")
        path = scope.get("path", "")
        status_code = 500
        acquired = False

        async def send_with_context(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                MutableHeaders(scope=message).append("X-Request-ID", request_id)
            await send(message)

        if self.metrics:
            self.metrics.request_started()
        try:
            if (
                self.settings
                and self.settings.rate_limit_enabled
                and self.settings.app_env != "test"
                and self.rate_limiter
                and path not in _PROTECTION_EXEMPT_PATHS
            ):
                decision = await self.rate_limiter.check(self._identity(scope, headers))
                if not decision.allowed:
                    status_code = 429
                    if self.metrics:
                        self.metrics.rejected("rate_limit")
                    await self._send_error(
                        send_with_context,
                        status=429,
                        code="RATE_LIMIT_EXCEEDED",
                        message="Too many requests",
                        request_id=request_id,
                        headers=[(b"retry-after", str(decision.retry_after).encode())],
                    )
                    return

            if self._semaphore and path not in _PROTECTION_EXEMPT_PATHS:
                try:
                    wait_seconds = self.settings.request_concurrency_wait_seconds
                    async with asyncio.timeout(wait_seconds):
                        await self._semaphore.acquire()
                        acquired = True
                except TimeoutError:
                    status_code = 503
                    if self.metrics:
                        self.metrics.rejected("concurrency")
                    await self._send_error(
                        send_with_context,
                        status=503,
                        code="SERVER_BUSY",
                        message="Server concurrency limit reached",
                        request_id=request_id,
                        headers=[(b"retry-after", b"1")],
                    )
                    return

            if self.settings and not _is_timeout_exempt_path(path):
                timeout = asyncio.timeout(self.settings.request_timeout_seconds)
                try:
                    async with timeout:
                        await self.app(scope, receive, send_with_context)
                except TimeoutError:
                    # 下游主动抛出的 TimeoutError 不应被误报为 HTTP 总超时。
                    if not timeout.expired():
                        raise
                    status_code = 504
                    if self.metrics:
                        self.metrics.rejected("timeout")
                    await self._send_error(
                        send_with_context,
                        status=504,
                        code="REQUEST_TIMEOUT",
                        message="Request processing timed out",
                        request_id=request_id,
                    )
            else:
                await self.app(scope, receive, send_with_context)
        finally:
            if acquired and self._semaphore:
                self._semaphore.release()
            elapsed = time.perf_counter() - started
            # FastAPI include_router 的嵌套路由对象可能不含外层 prefix；从原始完整路径
            # 替换已解析的 path 参数，可同时保留 `/api/v1` 并避免 UUID 造成高基数。
            route = path
            for name, value in scope.get("path_params", {}).items():
                route = route.replace(str(value), "{" + name + "}", 1)
            if self.metrics:
                self.metrics.request_finished(method, route, status_code, elapsed)
            client = scope.get("client")
            logger.info(
                "request_completed",
                extra={
                    "fields": {
                        "method": method,
                        "route": route,
                        "status_code": status_code,
                        "latency_ms": round(elapsed * 1000, 2),
                        "client_ip": client[0] if client else None,
                    }
                },
            )
            request_id_context.reset(token)
