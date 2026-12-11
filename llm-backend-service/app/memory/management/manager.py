"""Memory 去重、冲突、版本、生命周期和用户控制的统一事务入口。"""

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.memory.core import (
    MemoryCreate,
    MemoryRecord,
    MemoryScope,
    MemoryStatus,
    MemoryType,
)
from app.memory.management.conflict import MemoryConflictDetector
from app.memory.management.schemas import (
    MemoryActorType,
    MemoryAuditView,
    MemoryManagementCommand,
    MemoryUserSettingUpdate,
    MemoryUserSettingView,
    MemoryWriteAction,
    MemoryWriteResult,
)
from app.memory.storage import (
    DuplicateMemoryError,
    MemoryEmbeddingService,
    MemoryNotFoundError,
    MemoryRevision,
    StaleMemoryVersionError,
)
from app.repositories.memory_audit_repository import (
    MemoryAuditRepository,
    MemoryUserSettingRepository,
)
from app.repositories.memory_repository import MemoryRepository


class MemoryManager:
    """外部模型调用在事务外完成，最终状态和审计在同一事务提交。"""

    def __init__(
        self,
        session: AsyncSession,
        embedding_service: MemoryEmbeddingService,
        settings: Settings,
        *,
        conflict_detector: MemoryConflictDetector | None = None,
        tenant_id: str = "dev-tenant",
    ) -> None:
        self.session = session
        self.memories = MemoryRepository(session, tenant_id)
        self.audit = MemoryAuditRepository(session, tenant_id)
        self.user_settings = MemoryUserSettingRepository(session, tenant_id)
        self.embedding_service = embedding_service
        self.settings = settings
        self.conflict_detector = conflict_detector or MemoryConflictDetector()

    async def save_candidate(
        self, command: MemoryManagementCommand
    ) -> MemoryWriteResult:
        """自动选择 INSERT、MERGE、SUPERSEDE、确认或拒绝。"""

        setting = await self._ensure_user_setting(command.save.user_id)
        decision = command.save.decision
        if not setting.memory_enabled:
            return await self._reject(command, "memory_disabled")
        if command.automatic and not setting.auto_extract_enabled:
            return await self._reject(command, "automatic_memory_disabled")
        if decision.memory_type.value not in setting.allowed_types:
            return await self._reject(command, "memory_type_disabled")

        draft = self._draft(command)
        exact = await self.memories.find_active_duplicate(
            user_id=draft.user_id,
            memory_type=draft.memory_type,
            content=draft.content,
        )
        if exact is not None:
            await self.audit.append(
                memory_id=exact.id,
                user_id=draft.user_id,
                request_id=command.request_id,
                event_type="merge",
                actor_type=command.actor_type.value,
                reason_code="exact_duplicate",
                old_version=exact.version,
                new_version=exact.version,
                event_data={"strategy": "reuse_existing"},
            )
            await self.session.commit()
            return MemoryWriteResult(
                action=MemoryWriteAction.MERGE,
                record=MemoryRecord.model_validate(exact),
                related_memory_id=exact.id,
                similarity=1.0,
                reason_code="exact_duplicate",
            )

        # 先结束设置/查重产生的只读事务，再调用真实 Embedding。
        await self.session.rollback()
        embedded = await self.embedding_service.embed(draft.content)
        similar = await self.memories.find_similar_active(
            user_id=draft.user_id,
            memory_type=draft.memory_type,
            memory_scope=draft.memory_scope,
            conversation_id=draft.conversation_id,
            query_vector=list(embedded.vector),
            embedding_provider=embedded.provider,
            embedding_model=embedded.model,
            embedding_dimension=embedded.dimension,
            limit=self.settings.memory_management_candidate_limit,
        )
        nearest = similar[0] if similar else None
        if nearest is not None:
            existing, similarity = nearest
            conflict = self.conflict_detector.assess(
                existing,
                new_content=draft.content,
                new_structured_data=draft.structured_data,
                explicit_correction=command.correction,
                similarity=similarity,
                conflict_threshold=(
                    self.settings.memory_management_conflict_similarity_threshold
                ),
            )
            if conflict.conflicting:
                if not command.confirmed:
                    await self.audit.append(
                        memory_id=existing.id,
                        user_id=draft.user_id,
                        request_id=command.request_id,
                        event_type="reject",
                        actor_type=command.actor_type.value,
                        reason_code="conflict_confirmation_required",
                        old_version=existing.version,
                        event_data={
                            "conflict_reason": conflict.reason_code,
                            "similarity": round(similarity, 6),
                        },
                    )
                    await self.session.commit()
                    return MemoryWriteResult(
                        action=MemoryWriteAction.CONFIRMATION_REQUIRED,
                        related_memory_id=existing.id,
                        similarity=similarity,
                        requires_confirmation=True,
                        reason_code=conflict.reason_code or "memory_conflict",
                    )
                return await self._supersede(
                    command,
                    draft=draft,
                    existing=existing,
                    similarity=similarity,
                    embedded=embedded,
                    reason_code=conflict.reason_code or "confirmed_conflict",
                )
            if (
                similarity
                >= self.settings.memory_management_duplicate_similarity_threshold
            ):
                await self.audit.append(
                    memory_id=existing.id,
                    user_id=draft.user_id,
                    request_id=command.request_id,
                    event_type="merge",
                    actor_type=command.actor_type.value,
                    reason_code="semantic_duplicate",
                    old_version=existing.version,
                    new_version=existing.version,
                    event_data={
                        "strategy": "reuse_existing",
                        "similarity": round(similarity, 6),
                    },
                )
                await self.session.commit()
                return MemoryWriteResult(
                    action=MemoryWriteAction.MERGE,
                    record=MemoryRecord.model_validate(existing),
                    related_memory_id=existing.id,
                    similarity=similarity,
                    reason_code="semantic_duplicate",
                )
        return await self._insert(command, draft=draft, embedded=embedded)

    async def update(
        self,
        *,
        memory_id: UUID,
        user_id: str,
        expected_version: int,
        revision: MemoryRevision,
        request_id: str,
        actor_type: MemoryActorType = MemoryActorType.USER,
    ) -> MemoryWriteResult:
        current = await self._require_active(memory_id, user_id, expected_version)
        validated = MemoryCreate(
            user_id=user_id,
            conversation_id=current.conversation_id,
            memory_type=current.memory_type,
            memory_scope=current.memory_scope,
            content=revision.content,
            summary=revision.summary,
            structured_data=revision.structured_data,
            importance_score=revision.importance_score,
            confidence_score=revision.confidence_score,
            source_type=revision.source_type,
            source_reference=revision.source_reference,
            expires_at=revision.expires_at,
        )
        await self.session.rollback()
        embedded = await self.embedding_service.embed(validated.content)
        try:
            updated = await self.memories.revise_active(
                memory_id,
                user_id,
                expected_version=expected_version,
                memory_type=validated.memory_type,
                content=validated.content,
                summary=validated.summary,
                structured_data=validated.structured_data,
                importance_score=validated.importance_score,
                confidence_score=validated.confidence_score,
                source_type=validated.source_type.value,
                source_reference=validated.source_reference.model_dump(
                    mode="json", exclude_none=True
                ),
                expires_at=validated.expires_at,
                embedding=list(embedded.vector),
                embedding_provider=embedded.provider,
                embedding_model=embedded.model,
                embedding_dimension=embedded.dimension,
            )
            if updated is None:
                raise StaleMemoryVersionError("memory version has changed")
            await self.audit.append(
                memory_id=memory_id,
                user_id=user_id,
                request_id=request_id,
                event_type="update",
                actor_type=actor_type.value,
                reason_code="user_revision",
                old_version=expected_version,
                new_version=expected_version + 1,
            )
            await self.session.commit()
            return MemoryWriteResult(
                action=MemoryWriteAction.UPDATE,
                record=MemoryRecord.model_validate(updated),
                reason_code="user_revision",
            )
        except IntegrityError as exc:
            await self.session.rollback()
            raise DuplicateMemoryError(
                "revision duplicates another active memory"
            ) from exc
        except Exception:
            await self.session.rollback()
            raise

    async def delete(
        self,
        *,
        memory_id: UUID,
        user_id: str,
        expected_version: int,
        request_id: str,
        actor_type: MemoryActorType = MemoryActorType.USER,
    ) -> MemoryWriteResult:
        await self._require_active(memory_id, user_id, expected_version)
        deleted = await self.memories.mark_deleted(
            memory_id, user_id, expected_version=expected_version
        )
        if deleted is None:
            await self.session.rollback()
            raise StaleMemoryVersionError("memory version has changed")
        await self.audit.append(
            memory_id=memory_id,
            user_id=user_id,
            request_id=request_id,
            event_type="delete",
            actor_type=actor_type.value,
            reason_code="user_deleted",
            old_version=expected_version,
            new_version=expected_version + 1,
            event_data={"vector_removed": True, "search_index_removed": True},
        )
        await self.session.commit()
        return MemoryWriteResult(
            action=MemoryWriteAction.DELETE,
            record=MemoryRecord.model_validate(deleted),
            reason_code="user_deleted",
        )

    async def expire(
        self,
        *,
        memory_id: UUID,
        user_id: str,
        expected_version: int,
        request_id: str,
    ) -> MemoryWriteResult:
        await self._require_active(memory_id, user_id, expected_version)
        expired = await self.memories.mark_expired(
            memory_id, user_id, expected_version=expected_version
        )
        if expired is None:
            await self.session.rollback()
            raise StaleMemoryVersionError("memory version has changed")
        await self.audit.append(
            memory_id=memory_id,
            user_id=user_id,
            request_id=request_id,
            event_type="expire",
            actor_type=MemoryActorType.SYSTEM.value,
            reason_code="manual_expiration",
            old_version=expected_version,
            new_version=expected_version + 1,
        )
        await self.session.commit()
        return MemoryWriteResult(
            action=MemoryWriteAction.EXPIRE,
            record=MemoryRecord.model_validate(expired),
            reason_code="manual_expiration",
        )

    async def clear_scope(
        self,
        *,
        user_id: str,
        memory_scope: MemoryScope,
        request_id: str,
        conversation_id: UUID | None = None,
    ) -> int:
        ids = await self.memories.clear_scope(
            user_id=user_id,
            memory_scope=memory_scope,
            conversation_id=conversation_id,
        )
        for memory_id in ids:
            await self.audit.append(
                memory_id=memory_id,
                user_id=user_id,
                request_id=request_id,
                event_type="delete",
                actor_type=MemoryActorType.USER.value,
                reason_code="scope_cleared",
                event_data={"scope": memory_scope.value},
            )
        await self.session.commit()
        return len(ids)

    async def list_memories(
        self,
        *,
        user_id: str,
        limit: int = 50,
        offset: int = 0,
        status: MemoryStatus = MemoryStatus.ACTIVE,
        memory_type: MemoryType | None = None,
        memory_scope: MemoryScope | None = None,
    ) -> tuple[MemoryRecord, ...]:
        items = await self.memories.list_for_user(
            user_id,
            limit=limit,
            offset=offset,
            status=status,
            memory_type=memory_type,
            memory_scope=memory_scope,
        )
        return tuple(MemoryRecord.model_validate(item) for item in items)

    async def get_memory(self, *, memory_id: UUID, user_id: str) -> MemoryRecord:
        item = await self.memories.get_for_user(
            memory_id, user_id, include_deleted=True
        )
        if item is None:
            raise MemoryNotFoundError("memory not found")
        return MemoryRecord.model_validate(item)

    async def list_audit(
        self, *, memory_id: UUID, user_id: str
    ) -> tuple[MemoryAuditView, ...]:
        if await self.memories.get_for_user(
            memory_id, user_id, include_deleted=True
        ) is None:
            raise MemoryNotFoundError("memory not found")
        events = await self.audit.list_for_memory(
            memory_id=memory_id, user_id=user_id
        )
        return tuple(MemoryAuditView.model_validate(item) for item in events)

    async def get_user_setting(self, user_id: str) -> MemoryUserSettingView:
        item = await self._ensure_user_setting(user_id)
        return MemoryUserSettingView.model_validate(item)

    async def update_user_setting(
        self, *, user_id: str, update: MemoryUserSettingUpdate
    ) -> MemoryUserSettingView:
        self._validate_setting_limits(update)
        await self._ensure_user_setting(user_id)
        item = await self.user_settings.update(
            user_id=user_id,
            expected_version=update.expected_version,
            memory_enabled=update.memory_enabled,
            auto_extract_enabled=update.auto_extract_enabled,
            allowed_types=[item.value for item in update.allowed_types],
            short_term_ttl_seconds=update.short_term_ttl_seconds,
            retrieval_top_k=update.retrieval_top_k,
            context_token_budget=update.context_token_budget,
        )
        if item is None:
            await self.session.rollback()
            raise StaleMemoryVersionError("memory setting version has changed")
        await self.session.commit()
        return MemoryUserSettingView.model_validate(item)

    async def _insert(self, command, *, draft, embedded) -> MemoryWriteResult:
        try:
            stored = await self.memories.create(
                draft,
                embedding_provider=embedded.provider,
                embedding_model=embedded.model,
                embedding_dimension=embedded.dimension,
                embedding=list(embedded.vector),
            )
            await self.audit.append(
                memory_id=stored.id,
                user_id=draft.user_id,
                request_id=command.request_id,
                event_type="insert",
                actor_type=command.actor_type.value,
                reason_code="new_memory",
                new_version=stored.version,
                event_data={"type": draft.memory_type.value, "scope": draft.memory_scope.value},
            )
            await self.session.commit()
            return MemoryWriteResult(
                action=MemoryWriteAction.INSERT,
                record=MemoryRecord.model_validate(stored),
                reason_code="new_memory",
            )
        except IntegrityError:
            await self.session.rollback()
            duplicate = await self.memories.find_active_duplicate(
                user_id=draft.user_id,
                memory_type=draft.memory_type,
                content=draft.content,
            )
            if duplicate is None:
                raise
            await self.audit.append(
                memory_id=duplicate.id,
                user_id=draft.user_id,
                request_id=command.request_id,
                event_type="merge",
                actor_type=command.actor_type.value,
                reason_code="concurrent_duplicate",
                old_version=duplicate.version,
                new_version=duplicate.version,
            )
            await self.session.commit()
            return MemoryWriteResult(
                action=MemoryWriteAction.MERGE,
                record=MemoryRecord.model_validate(duplicate),
                related_memory_id=duplicate.id,
                similarity=1.0,
                reason_code="concurrent_duplicate",
            )
        except Exception:
            await self.session.rollback()
            raise

    async def _supersede(
        self,
        command,
        *,
        draft,
        existing,
        similarity: float,
        embedded,
        reason_code: str,
    ) -> MemoryWriteResult:
        old_version = existing.version
        old_id = existing.id
        try:
            old = await self.memories.mark_superseded(
                old_id, draft.user_id, expected_version=old_version
            )
            if old is None:
                raise StaleMemoryVersionError("memory version has changed")
            stored = await self.memories.create(
                draft,
                embedding_provider=embedded.provider,
                embedding_model=embedded.model,
                embedding_dimension=embedded.dimension,
                embedding=list(embedded.vector),
            )
            stored.version = old_version + 1
            stored.supersedes_id = old_id
            await self.session.flush()
            await self.audit.append(
                memory_id=old_id,
                user_id=draft.user_id,
                request_id=command.request_id,
                event_type="supersede",
                actor_type=command.actor_type.value,
                reason_code="superseded_by_new_version",
                old_version=old_version,
                new_version=old_version + 1,
                event_data={"new_memory_id": str(stored.id)},
            )
            await self.audit.append(
                memory_id=stored.id,
                user_id=draft.user_id,
                request_id=command.request_id,
                event_type="supersede",
                actor_type=command.actor_type.value,
                reason_code=reason_code,
                old_version=old_version,
                new_version=stored.version,
                event_data={
                    "superseded_memory_id": str(old_id),
                    "similarity": round(similarity, 6),
                },
            )
            await self.session.refresh(stored)
            snapshot = MemoryRecord.model_validate(stored)
            await self.session.commit()
            return MemoryWriteResult(
                action=MemoryWriteAction.SUPERSEDE,
                record=snapshot,
                related_memory_id=old_id,
                similarity=similarity,
                reason_code=reason_code,
            )
        except Exception:
            await self.session.rollback()
            raise

    async def _reject(
        self, command: MemoryManagementCommand, reason_code: str
    ) -> MemoryWriteResult:
        await self.audit.append(
            memory_id=None,
            user_id=command.save.user_id,
            request_id=command.request_id,
            event_type="reject",
            actor_type=command.actor_type.value,
            reason_code=reason_code,
        )
        await self.session.commit()
        return MemoryWriteResult(
            action=MemoryWriteAction.REJECTED, reason_code=reason_code
        )

    async def _require_active(self, memory_id, user_id, expected_version):
        item = await self.memories.get_for_user(memory_id, user_id)
        if item is None or item.status != MemoryStatus.ACTIVE.value:
            await self.session.rollback()
            raise MemoryNotFoundError("active memory not found")
        if item.version != expected_version:
            await self.session.rollback()
            raise StaleMemoryVersionError("memory version has changed")
        return item

    async def _ensure_user_setting(self, user_id: str):
        item = await self.user_settings.get(user_id)
        if item is not None:
            return item
        item = await self.user_settings.create_default(
            user_id=user_id,
            allowed_types=[item.value for item in MemoryType],
            short_term_ttl_seconds=(
                self.settings.memory_classification_short_term_ttl_seconds
            ),
            retrieval_top_k=self.settings.memory_retrieval_default_top_k,
            context_token_budget=min(
                2_000, self.settings.memory_user_context_token_budget_max
            ),
        )
        await self.session.commit()
        return item

    def _draft(self, command: MemoryManagementCommand) -> MemoryCreate:
        decision = command.save.decision
        return MemoryCreate(
            user_id=command.save.user_id,
            conversation_id=command.save.conversation_id,
            memory_type=decision.memory_type,
            memory_scope=decision.memory_scope,
            content=decision.content,
            summary=command.save.summary,
            structured_data=command.save.structured_data,
            importance_score=decision.importance_score,
            confidence_score=decision.confidence_score,
            source_type=command.save.source_type,
            source_reference=command.save.source_reference,
            expires_at=decision.expires_at,
        )

    def _validate_setting_limits(self, update: MemoryUserSettingUpdate) -> None:
        if (
            update.short_term_ttl_seconds
            > self.settings.memory_classification_max_short_term_ttl_seconds
        ):
            raise ValueError("short-term TTL exceeds deployment maximum")
        if update.retrieval_top_k > self.settings.memory_retrieval_max_top_k:
            raise ValueError("retrieval top_k exceeds deployment maximum")
        if (
            update.context_token_budget
            > self.settings.memory_user_context_token_budget_max
        ):
            raise ValueError("context token budget exceeds deployment maximum")
