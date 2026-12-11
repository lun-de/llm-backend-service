"""错误收集系统 MCP 领域客户端。"""

from __future__ import annotations

from typing import Any

from app.integrations.mcp.base_client import JsonRpcMcpClient


class ErrorCollectionMcpClient:
    """把业务方法映射到 error_collection 的 MCP tool contract。"""

    def __init__(self, client: JsonRpcMcpClient) -> None:
        self.client = client

    async def error_search(self, **arguments: Any) -> Any:
        return await self.client.call_tool("error_search", arguments)

    async def error_ingest(self, *, items: list[dict[str, Any]], operation_id: str) -> Any:
        return await self.client.call_tool(
            "error_ingest", {"items": items, "operationId": operation_id}
        )

    async def error_review(
        self, *, signature_id: str, decision: str, reason: str, operation_id: str
    ) -> Any:
        return await self.client.call_tool(
            "error_review",
            {
                "signatureId": signature_id,
                "decision": decision,
                "reason": reason,
                "operationId": operation_id,
            },
        )

    async def event_search_unresolved(self, **arguments: Any) -> Any:
        return await self.client.call_tool("event_search_unresolved", arguments)

    async def event_search_completed(self, **arguments: Any) -> Any:
        """查询已完成事件（RESOLVED/CLOSED）。"""
        return await self.client.call_tool("event_search_completed", arguments)

    async def event_get(self, event_id: str) -> Any:
        return await self.client.call_tool("event_get", {"eventId": event_id})

    async def event_update(self, **arguments: Any) -> Any:
        return await self.client.call_tool("event_update", arguments)

    async def event_close(self, **arguments: Any) -> Any:
        return await self.client.call_tool("event_close", arguments)

