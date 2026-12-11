"""Memory API 业务编排与用户权限边界。"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.memory.classification import ClassificationDecision, ClassificationDisposition, MemoryPolicy
from app.memory.core import MemoryScope, MemorySourceReference, MemorySourceType, MemoryStatus, MemoryType
from app.memory.management import (
    MemoryActorType,
    MemoryManagementCommand,
    MemoryManager,
    MemoryUserSettingUpdate,
    MemoryWriteAction,
)
from app.memory.retrieval import MemoryRetrievalQuery, MemoryRetriever
from app.memory.storage import (
    DuplicateMemoryError,
    MemoryNotFoundError,
    MemoryRevision,
    MemorySaveCommand,
    StaleMemoryVersionError,
)
from app.repositories.conversation_repository import ConversationRepository
from app.schemas.memory import (
    MemoryCreateRequest,
    MemorySearchRequest,
    MemorySettingRequest,
    MemoryUpdateRequest,
)
from app.services.memory_extraction_service import MemoryExtractionService


class MemoryService:
    """Router 不接触 Repository；所有身份均来自认证上下文。"""

    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        manager: MemoryManager,
        retriever: MemoryRetriever,
        extraction: MemoryExtractionService,
    ) -> None:
        self.session = session
        self.settings = settings
        self.manager = manager
        self.retriever = retriever
        self.extraction = extraction
        self.conversations = ConversationRepository(session)
        self.policy = MemoryPolicy.from_settings(settings)

    async def create(self, *, user_id: str, request_id: str, payload: MemoryCreateRequest):
        if payload.conversation_id is not None:
            await self._require_conversation(payload.conversation_id, user_id)
        safety = self.policy.assess_safety(payload.content, payload.summary or "")
        if safety.blocked:
            raise AppError("MEMORY_SENSITIVE_BLOCKED", "Sensitive memory cannot be stored", status_code=400)
        if safety.confirmation_required:
            raise AppError(
                "MEMORY_SENSITIVE_CONFIRMATION_REQUIRED",
                "Sensitive memory requires a dedicated confirmation flow",
                status_code=409,
                details={"categories": list(safety.categories)},
            )
        now = datetime.now(UTC)
        expires_at = payload.expires_at
        if expires_at is not None and expires_at <= now:
            raise AppError(
                "MEMORY_EXPIRATION_INVALID",
                "Memory expiration must be in the future",
                status_code=422,
            )
        disposition = ClassificationDisposition.LONG_TERM
        if payload.memory_scope is MemoryScope.SESSION:
            disposition = ClassificationDisposition.SHORT_TERM
            setting = await self.manager.get_user_setting(user_id)
            expires_at = expires_at or now + timedelta(
                seconds=setting.short_term_ttl_seconds
            )
            if expires_at > now + timedelta(
                seconds=self.settings.memory_classification_max_short_term_ttl_seconds
            ):
                raise AppError(
                    "MEMORY_EXPIRATION_INVALID",
                    "Session memory expiration exceeds the deployment maximum",
                    status_code=422,
                )
        decision = ClassificationDecision(
            content=payload.content,
            memory_type=payload.memory_type,
            memory_scope=payload.memory_scope,
            disposition=disposition,
            should_save=True,
            importance_score=payload.importance_score,
            confidence_score=payload.confidence_score,
            requires_confirmation=False,
            expires_at=expires_at,
            policy_version=self.policy.version,
            reason_codes=("explicit_manual_create",),
        )
        try:
            result = await self.manager.save_candidate(
                MemoryManagementCommand(
                    save=MemorySaveCommand(
                        user_id=user_id,
                        conversation_id=payload.conversation_id,
                        decision=decision,
                        source_type=MemorySourceType.MANUAL,
                        source_reference=MemorySourceReference(request_id=request_id),
                        summary=payload.summary,
                        structured_data=payload.structured_data,
                    ),
                    request_id=request_id,
                    actor_type=MemoryActorType.USER,
                    automatic=False,
                    confirmed=payload.confirm_conflict,
                )
            )
            if result.action is MemoryWriteAction.CONFIRMATION_REQUIRED:
                raise AppError(
                    "MEMORY_CONFLICT_CONFIRMATION_REQUIRED",
                    "Memory conflicts with an active record",
                    status_code=409,
                    details={
                        "related_memory_id": (
                            str(result.related_memory_id)
                            if result.related_memory_id is not None
                            else None
                        )
                    },
                )
            if result.action is MemoryWriteAction.REJECTED:
                raise AppError(
                    "MEMORY_WRITE_REJECTED",
                    "Memory write is disabled by user policy",
                    status_code=403,
                    details={"reason_code": result.reason_code},
                )
            return result
        except DuplicateMemoryError as exc:
            raise AppError("MEMORY_DUPLICATE", "Memory duplicates an active record", status_code=409) from exc

    async def list(self, *, user_id: str, limit: int, offset: int, status: MemoryStatus, memory_type: MemoryType | None, memory_scope: MemoryScope | None):
        return await self.manager.list_memories(
            user_id=user_id,
            limit=limit,
            offset=offset,
            status=status,
            memory_type=memory_type,
            memory_scope=memory_scope,
        )

    async def get(self, *, memory_id: UUID, user_id: str):
        try:
            return await self.manager.get_memory(memory_id=memory_id, user_id=user_id)
        except MemoryNotFoundError as exc:
            raise self._not_found() from exc

    async def update(self, *, memory_id: UUID, user_id: str, request_id: str, payload: MemoryUpdateRequest):
        current = await self.get(memory_id=memory_id, user_id=user_id)
        next_content = payload.content if payload.content is not None else current.content
        next_summary = (
            payload.summary if "summary" in payload.model_fields_set else current.summary
        )
        safety = self.policy.assess_safety(next_content, next_summary or "")
        if safety.blocked or safety.confirmation_required:
            raise AppError(
                "MEMORY_SENSITIVE_BLOCKED",
                "Sensitive memory cannot be stored",
                status_code=400,
            )
        expires_at = current.expires_at
        if payload.clear_expiration:
            expires_at = None
        elif "expires_at" in payload.model_fields_set:
            expires_at = payload.expires_at
        try:
            return await self.manager.update(
                memory_id=memory_id,
                user_id=user_id,
                expected_version=payload.expected_version,
                revision=MemoryRevision(
                    content=next_content,
                    summary=next_summary,
                    structured_data=(payload.structured_data if payload.structured_data is not None else current.structured_data),
                    importance_score=(payload.importance_score if payload.importance_score is not None else current.importance_score),
                    confidence_score=(payload.confidence_score if payload.confidence_score is not None else current.confidence_score),
                    source_type=MemorySourceType.MANUAL,
                    source_reference=MemorySourceReference(request_id=request_id),
                    expires_at=expires_at,
                ),
                request_id=request_id,
                actor_type=MemoryActorType.USER,
            )
        except MemoryNotFoundError as exc:
            raise self._not_found() from exc
        except StaleMemoryVersionError as exc:
            raise AppError("MEMORY_VERSION_CONFLICT", "Memory version has changed", status_code=409) from exc
        except DuplicateMemoryError as exc:
            raise AppError("MEMORY_DUPLICATE", "Memory duplicates an active record", status_code=409) from exc

    async def delete(self, *, memory_id: UUID, user_id: str, request_id: str, expected_version: int):
        try:
            return await self.manager.delete(
                memory_id=memory_id,
                user_id=user_id,
                expected_version=expected_version,
                request_id=request_id,
                actor_type=MemoryActorType.USER,
            )
        except MemoryNotFoundError as exc:
            raise self._not_found() from exc
        except StaleMemoryVersionError as exc:
            raise AppError("MEMORY_VERSION_CONFLICT", "Memory version has changed", status_code=409) from exc

    async def search(
        self, *, user_id: str, request_id: str, payload: MemorySearchRequest,
        tenant_id: str = "dev-tenant",
    ):
        if MemoryScope.SESSION in payload.scopes:
            if payload.conversation_id is None:
                raise AppError("MEMORY_CONVERSATION_REQUIRED", "Session search requires conversation_id", status_code=422)
            await self._require_conversation(payload.conversation_id, user_id)
        return await self.retriever.retrieve(
            MemoryRetrievalQuery(
                user_id=user_id,
                tenant_id=tenant_id,
                request_id=request_id,
                query=payload.query,
                conversation_id=payload.conversation_id,
                scopes=payload.scopes,
                mode=payload.mode,
                top_k=payload.top_k,
                minimum_relevance=payload.minimum_relevance,
            )
        )

    async def extract(self, *, user_id: str, conversation_id: UUID, model: str | None):
        return await self.extraction.extract_conversation(
            user_id=user_id, conversation_id=conversation_id, model=model
        )

    async def get_settings(self, user_id: str):
        return await self.manager.get_user_setting(user_id)

    async def update_settings(self, *, user_id: str, payload: MemorySettingRequest):
        try:
            return await self.manager.update_user_setting(
                user_id=user_id,
                update=MemoryUserSettingUpdate(**payload.model_dump()),
            )
        except StaleMemoryVersionError as exc:
            raise AppError("MEMORY_SETTING_VERSION_CONFLICT", "Memory setting version has changed", status_code=409) from exc

    async def clear(self, *, user_id: str, request_id: str, memory_scope: MemoryScope, conversation_id: UUID | None):
        if conversation_id is not None:
            await self._require_conversation(conversation_id, user_id)
        return await self.manager.clear_scope(
            user_id=user_id,
            memory_scope=memory_scope,
            request_id=request_id,
            conversation_id=conversation_id,
        )

    async def audit(self, *, memory_id: UUID, user_id: str):
        try:
            return await self.manager.list_audit(memory_id=memory_id, user_id=user_id)
        except MemoryNotFoundError as exc:
            raise self._not_found() from exc

    async def _require_conversation(self, conversation_id: UUID, user_id: str) -> None:
        if await self.conversations.get_for_user(conversation_id, user_id) is None:
            raise AppError("CONVERSATION_NOT_FOUND", "Conversation not found", status_code=404)

    @staticmethod
    def _not_found() -> AppError:
        return AppError("MEMORY_NOT_FOUND", "Memory not found", status_code=404)
