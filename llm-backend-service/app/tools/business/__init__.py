"""Agent 可调用的受控业务工具集合。"""

from app.services.order_analysis_service import OrderAnalysisService
from app.tools.business.knowledge_tools import (
    KnowledgeSearchGateway,
    KnowledgeSearchTool,
)
from app.tools.business.order_tools import order_tool_definitions
from app.tools.business.error_collection_tools import error_collection_tool_definitions
from app.integrations.mcp.error_collection_client import ErrorCollectionMcpClient
from app.tools.types import ToolDefinition
from app.core.config import Settings


def business_tool_definitions(
    *,
    order_service: OrderAnalysisService | None = None,
    knowledge_gateway: KnowledgeSearchGateway | None = None,
    error_collection_client: ErrorCollectionMcpClient | None = None,
    settings: Settings | None = None,
) -> tuple[ToolDefinition, ...]:
    definitions = (
        *order_tool_definitions(order_service),
        KnowledgeSearchTool(knowledge_gateway).to_definition(),
    )
    if error_collection_client is not None:
        if settings is None:
            raise ValueError("settings are required for error collection tools")
        definitions = (*definitions, *error_collection_tool_definitions(error_collection_client, settings))
    return definitions


__all__ = ["business_tool_definitions"]
