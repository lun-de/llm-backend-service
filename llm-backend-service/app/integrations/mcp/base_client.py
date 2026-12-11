"""面向 streamable HTTP MCP 服务的最小 JSON-RPC 客户端。"""

from __future__ import annotations

import asyncio
from itertools import count
from typing import Any

import httpx


class McpClientError(RuntimeError):
    """MCP HTTP、JSON-RPC 或工具执行错误。"""

    def __init__(self, message: str, *, code: str = "MCP_ERROR", retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class JsonRpcMcpClient:
    """不依赖 MCP SDK 的受控客户端；Token 永远不进入异常消息。"""

    def __init__(
        self,
        *,
        url: str,
        token: str,
        protocol_version: str = "2026-07-28",
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
    ) -> None:
        if not url.strip() or not token.strip():
            raise ValueError("MCP URL and token are required")
        self.url = url
        self._token = token
        self.protocol_version = protocol_version
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._ids = count(1)
        self._initialized = False
        self._initialize_lock = asyncio.Lock()

    async def initialize(self) -> dict[str, Any]:
        async with self._initialize_lock:
            if self._initialized:
                return {}
            result = await self._rpc(
                "initialize",
                {
                    "protocolVersion": self.protocol_version,
                    "capabilities": {},
                    "clientInfo": {"name": "llm-backend-service", "version": "0.1.0"},
                },
            )
            await self._rpc("notifications/initialized", {})
            self._initialized = True
            return result

    async def list_tools(self) -> list[dict[str, Any]]:
        await self.initialize()
        result = await self._rpc("tools/list", {})
        tools = result.get("tools", [])
        return tools if isinstance(tools, list) else []

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        await self.initialize()
        result = await self._rpc("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            structured = result.get("structuredContent")
            message = structured.get("message") if isinstance(structured, dict) else "MCP tool failed"
            raise McpClientError(str(message), code=str(structured.get("code", "MCP_TOOL_ERROR")) if isinstance(structured, dict) else "MCP_TOOL_ERROR")
        if "structuredContent" in result:
            return result["structuredContent"]
        content = result.get("content", [])
        return content

    async def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        request_id = next(self._ids)
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.post(
                        self.url,
                        json=payload,
                        headers={
                            "Authorization": f"Bearer {self._token}",
                            "Content-Type": "application/json",
                            "Accept": "application/json",
                        },
                    )
                if response.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                    await asyncio.sleep(0.25 * (2**attempt))
                    continue
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, dict):
                    raise McpClientError("MCP response must be a JSON object")
                if "error" in data:
                    error = data.get("error") or {}
                    raise McpClientError(
                        str(error.get("message", "MCP JSON-RPC error")),
                        code=str(error.get("data") or error.get("code") or "MCP_RPC_ERROR"),
                    )
                result = data.get("result")
                if not isinstance(result, dict):
                    return {}
                return result
            except (httpx.HTTPError, ValueError, McpClientError) as exc:
                last_error = exc
                if isinstance(exc, McpClientError) and not exc.retryable:
                    break
                if attempt >= self.max_retries:
                    break
                await asyncio.sleep(0.25 * (2**attempt))
        if isinstance(last_error, McpClientError):
            raise last_error
        raise McpClientError("MCP request failed", retryable=True) from last_error

