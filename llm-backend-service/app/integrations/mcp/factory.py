"""错误收集 MCP 客户端装配。"""

from app.core.config import Settings
from app.integrations.mcp.base_client import JsonRpcMcpClient
from app.integrations.mcp.error_collection_client import ErrorCollectionMcpClient


def build_error_collection_client(settings: Settings) -> ErrorCollectionMcpClient | None:
    if not settings.error_collection_enabled:
        return None
    return ErrorCollectionMcpClient(
        JsonRpcMcpClient(
            url=settings.error_collection_mcp_url,
            token=settings.error_collection_mcp_token.get_secret_value(),
            protocol_version=settings.error_collection_mcp_protocol_version,
            timeout_seconds=settings.error_collection_mcp_timeout_seconds,
            max_retries=settings.error_collection_mcp_max_retries,
        )
    )

