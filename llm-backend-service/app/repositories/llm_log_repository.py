"""LLM 日志 Repository，同时实现 TokenManager 所需的持久化 Sink。"""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.llm.token_manager import TokenRecord
from app.models.llm_request_log import LLMRequestLog


class LLMLogRepository:
    """保存成功 Usage 或失败摘要；不保存 API Key 和原始敏感异常。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def save(self, record: TokenRecord) -> None:
        self.session.add(
            LLMRequestLog(
                request_id=record.request_id,
                conversation_id=UUID(record.conversation_id) if record.conversation_id else None,
                user_id=record.user_id,
                model=record.model,
                input_tokens=record.usage.input_tokens,
                output_tokens=record.usage.output_tokens,
                total_tokens=record.usage.total_tokens,
                latency_ms=record.latency_ms,
                status="completed",
            )
        )
        await self.session.flush()

    async def save_failure(
        self,
        *,
        request_id: str,
        conversation_id: UUID | None,
        user_id: str,
        model: str,
        latency_ms: int,
        error_message: str,
        status: str = "failed",
    ) -> None:
        self.session.add(
            LLMRequestLog(
                request_id=request_id,
                conversation_id=conversation_id,
                user_id=user_id,
                model=model,
                input_tokens=0,
                output_tokens=0,
                total_tokens=0,
                latency_ms=latency_ms,
                status=status,
                error_message=error_message[:2_000],
            )
        )
        await self.session.flush()
