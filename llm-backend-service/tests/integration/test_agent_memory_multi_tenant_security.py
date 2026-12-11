"""Phase 14.9：Agent、Multi-Agent 与 Memory 跨租户隔离攻击测试。"""

from uuid import uuid4

import pytest

from app.agent import AgentStatePersistenceService
from app.models.agent_task import AgentTask
from app.repositories.memory_audit_repository import MemoryUserSettingRepository
from app.repositories.multi_agent_repository import MultiAgentRepository


@pytest.mark.asyncio
async def test_agent_task_same_user_cannot_cross_tenant(db_session):
    task = AgentTask(
        id=uuid4(),
        tenant_id="tenant-a",
        user_id="same-user",
        goal="安全测试",
        status="completed",
        state_payload={},
    )
    db_session.add(task)
    await db_session.commit()

    persistence = AgentStatePersistenceService(db_session)
    assert await persistence.get_task(task.id, "same-user", "tenant-a") is task
    assert await persistence.get_task(task.id, "same-user", "tenant-b") is None


@pytest.mark.asyncio
async def test_multi_agent_same_user_cannot_cross_tenant(db_session):
    repository = MultiAgentRepository(db_session)
    collaboration = await repository.create_collaboration(
        id=uuid4(),
        tenant_id="tenant-a",
        user_id="same-user",
        security_snapshot={},
        status="queued",
        goal="安全测试",
        input_payload={},
        policy_snapshot={},
        agent_snapshots=[],
        request_hash="0" * 64,
    )
    await db_session.commit()

    assert (
        await repository.get_collaboration_for_user(
            collaboration.id, "same-user", "tenant-a"
        )
        is collaboration
    )
    assert (
        await repository.get_collaboration_for_user(
            collaboration.id, "same-user", "tenant-b"
        )
        is None
    )


@pytest.mark.asyncio
async def test_memory_setting_isolated_by_tenant_even_for_same_user(db_session):
    tenant_a = MemoryUserSettingRepository(db_session, "tenant-a")
    tenant_b = MemoryUserSettingRepository(db_session, "tenant-b")
    common = {
        "user_id": "same-user",
        "allowed_types": ["semantic"],
        "short_term_ttl_seconds": 1800,
        "retrieval_top_k": 5,
        "context_token_budget": 2000,
    }
    first = await tenant_a.create_default(**common)
    second = await tenant_b.create_default(**common)
    await db_session.commit()

    assert first.tenant_id == "tenant-a"
    assert second.tenant_id == "tenant-b"
    assert await tenant_a.get("same-user") is first
    assert await tenant_b.get("same-user") is second
