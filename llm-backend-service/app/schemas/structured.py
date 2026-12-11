"""Phase 6 结构化输出的请求、业务模型和公共响应契约。"""

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.chat import ChatRequest, UsageView


class RiskLevel(StrEnum):
    """订单分析允许的风险等级。"""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class OrderAnalysis(BaseModel):
    """第一版订单分析结构；额外字段和错误类型均会被拒绝。"""

    model_config = ConfigDict(extra="forbid")

    order_count: int = Field(ge=0, description="订单数量，必须是非负整数")
    total_amount: float = Field(ge=0, description="订单总金额，必须是非负数")
    risk_level: RiskLevel = Field(description="风险等级：low、medium 或 high")
    analysis: str = Field(min_length=1, description="订单情况和风险判断的简要说明")

    @classmethod
    def response_format(cls) -> dict:
        """从 Pydantic 单一事实源生成 Responses API 严格 JSON Schema。"""

        schema = cls.model_json_schema()
        schema["additionalProperties"] = False
        return {
            "type": "json_schema",
            "name": "order_analysis",
            "description": "返回订单数量、金额、风险等级和分析说明。",
            "schema": schema,
            "strict": True,
        }


class StructuredChatRequest(ChatRequest):
    """订单结构化分析请求，与普通聊天共享会话和模型参数。"""


class StructuredChatResponse(BaseModel):
    """结构化分析结果及其持久化、模型和上下文统计。"""

    conversation_id: UUID
    user_message_id: UUID
    assistant_message_id: UUID
    output: OrderAnalysis
    schema_name: str = "order_analysis"
    model: str
    usage: UsageView
    context_tokens: int
    truncated_messages: int
