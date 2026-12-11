"""短期和长期 Memory 的事务、一致性、幂等与版本编排。"""

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.memory.classification import ClassificationDisposition
from app.memory.core import MemoryCreate, MemoryRecord, MemoryStatus
from app.memory.storage.embedding import MemoryEmbeddingService
from app.memory.storage.exceptions import (
    DuplicateMemoryError,
    MemoryNotFoundError,
    MemoryNotSavableError,
    StaleMemoryVersionError,
)
from app.memory.storage.schemas import (
    MemoryRevision,
    MemorySaveCommand,
    MemorySaveResult,
)
from app.repositories.memory_repository import MemoryRepository


class MemoryStorageService:
    """统一管理 Memory 写事务；上游模型 I/O 不与数据库写事务重叠。"""

    def __init__(
        self,
        session: AsyncSession,
        embedding_service: MemoryEmbeddingService,
    ) -> None:
        self.session = session
        self.repository = MemoryRepository(session)
        self.embedding_service = embedding_service

    async def save(self, command: MemorySaveCommand) -> MemorySaveResult:
        """幂等保存一个已获准的分类决策。"""

        decision = command.decision
        if not decision.should_save or decision.disposition not in {
            ClassificationDisposition.SHORT_TERM,
            ClassificationDisposition.LONG_TERM,
        }:
            raise MemoryNotSavableError("classification decision does not allow save")

        draft = MemoryCreate(
            user_id=command.user_id,
            conversation_id=command.conversation_id,
            memory_type=decision.memory_type,
            memory_scope=decision.memory_scope,
            content=decision.content,
            summary=command.summary,
            structured_data=command.structured_data,
            importance_score=decision.importance_score,
            confidence_score=decision.confidence_score,
            source_type=command.source_type,
            source_reference=command.source_reference,
            expires_at=decision.expires_at,
        )

        existing = await self.repository.find_active_duplicate(
            user_id=draft.user_id,
            memory_type=draft.memory_type,
            content=draft.content,
        )
        if existing is not None:
            snapshot = MemoryRecord.model_validate(existing)
            await self.session.rollback()
            return MemorySaveResult(record=snapshot, created=False)
        # 结束只读事务，网络 Embedding 期间不占用数据库事务。
        await self.session.rollback()
        embedded = await self.embedding_service.embed(draft.content)

        try:
            stored = await self.repository.create(
                draft,
                embedding_provider=embedded.provider,
                embedding_model=embedded.model,
                embedding_dimension=embedded.dimension,
                embedding=list(embedded.vector),
            )
            await self.session.commit()
            return MemorySaveResult(
                record=MemoryRecord.model_validate(stored), created=True
            )
        except IntegrityError as exc:
            # 唯一索引负责并发最终裁决；若另一请求已写入，则返回同一有效记录。
            await self.session.rollback()
            duplicate = await self.repository.find_active_duplicate(
                user_id=draft.user_id,
                memory_type=draft.memory_type,
                content=draft.content,
            )
            if duplicate is None:
                raise
            snapshot = MemoryRecord.model_validate(duplicate)
            await self.session.rollback()
            return MemorySaveResult(record=snapshot, created=False)
        except Exception:
            await self.session.rollback()
            raise

    async def revise(
        self,
        *,
        memory_id: UUID,
        user_id: str,
        expected_version: int,
        revision: MemoryRevision,
    ) -> MemoryRecord:
        """先生成新向量，再用乐观锁原子替换；失败不会覆盖旧有效版本。"""

        current = await self.repository.get_for_user(memory_id, user_id)
        if current is None or current.status != MemoryStatus.ACTIVE.value:
            await self.session.rollback()
            raise MemoryNotFoundError("active memory not found")
        if current.version != expected_version:
            await self.session.rollback()
            raise StaleMemoryVersionError("memory version has changed")

        memory_type = current.memory_type
        # 复用 Core Schema 对 Scope、敏感信息和结构化数据做最后一道校验。
        validated = MemoryCreate(
            user_id=user_id,
            conversation_id=current.conversation_id,
            memory_type=memory_type,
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
            updated = await self.repository.revise_active(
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
                await self.session.rollback()
                raise StaleMemoryVersionError("memory version has changed")
            await self.session.commit()
            return MemoryRecord.model_validate(updated)
        except IntegrityError as exc:
            await self.session.rollback()
            raise DuplicateMemoryError(
                "revision duplicates another active memory"
            ) from exc
        except Exception:
            await self.session.rollback()
            raise

    async def delete(
        self, *, memory_id: UUID, user_id: str, expected_version: int
    ) -> MemoryRecord:
        """执行用户隔离的逻辑删除，不物理移除审计记录。"""

        current = await self.repository.get_for_user(memory_id, user_id)
        if current is None or current.status != MemoryStatus.ACTIVE.value:
            await self.session.rollback()
            raise MemoryNotFoundError("active memory not found")
        if current.version != expected_version:
            await self.session.rollback()
            raise StaleMemoryVersionError("memory version has changed")
        deleted = await self.repository.mark_deleted(
            memory_id, user_id, expected_version=expected_version
        )
        if deleted is None:
            await self.session.rollback()
            raise StaleMemoryVersionError("memory version has changed")
        await self.session.commit()
        return MemoryRecord.model_validate(deleted)
