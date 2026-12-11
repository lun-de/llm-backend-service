from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.models.conversation import Conversation
from app.models.llm_request_log import LLMRequestLog
from app.models.message import Message
from app.models.memory import Memory
from app.models.security import (
    SecurityGroupMember,
    SecurityGroupRole,
    SecurityOrganizationUnit,
    SecurityPermissionGroup,
    SecurityUserOrganization,
)


def test_models_compile_for_postgresql() -> None:
    dialect = postgresql.dialect()
    for model in (Conversation, Message, LLMRequestLog, Memory):
        ddl = str(CreateTable(model.__table__).compile(dialect=dialect))
        assert "CREATE TABLE" in ddl
    assert "JSONB" in str(CreateTable(Message.__table__).compile(dialect=dialect))
    memory_ddl = str(CreateTable(Memory.__table__).compile(dialect=dialect))
    assert "VECTOR(512)" in memory_ddl
    assert "TSVECTOR" in memory_ddl
    # Phase 14 在真实数据表增加可信 Tenant 边界。
    assert "tenant_id VARCHAR(128) NOT NULL" in memory_ddl


def test_expected_indexes_are_declared() -> None:
    assert {index.name for index in Conversation.__table__.indexes} == {
        "ix_conversation_user_updated"
    }
    assert "ix_message_conversation_created" in {
        index.name for index in Message.__table__.indexes
    }
    assert {
        "ix_memory_user_status_updated",
        "ix_memory_user_type_status",
        "ix_memory_user_scope_status",
        "ix_memory_expires_at",
        "ix_memory_search_vector_gin",
        "ix_memory_embedding_hnsw",
        "uq_memory_user_type_hash_active",
    } == {index.name for index in Memory.__table__.indexes}


def test_phase_p1_security_models_compile_for_postgresql() -> None:
    """Phase P1 五张基础表必须能生成 PostgreSQL DDL，并声明关键约束。"""

    dialect = postgresql.dialect()
    models = (
        SecurityOrganizationUnit,
        SecurityUserOrganization,
        SecurityPermissionGroup,
        SecurityGroupMember,
        SecurityGroupRole,
    )
    for model in models:
        ddl = str(CreateTable(model.__table__).compile(dialect=dialect))
        assert "CREATE TABLE" in ddl
        assert "tenant_id VARCHAR(128) NOT NULL" in ddl

    assert "ck_security_org_unit_type" in {
        constraint.name for constraint in SecurityOrganizationUnit.__table__.constraints
    }
    assert "ck_security_user_org_status" in {
        constraint.name for constraint in SecurityUserOrganization.__table__.constraints
    }
    assert "ck_security_group_type" in {
        constraint.name for constraint in SecurityPermissionGroup.__table__.constraints
    }
    assert "ck_security_group_member_status" in {
        constraint.name for constraint in SecurityGroupMember.__table__.constraints
    }
    assert "ck_security_group_role_scope_type" in {
        constraint.name for constraint in SecurityGroupRole.__table__.constraints
    }
    assert "JSONB" in str(CreateTable(SecurityGroupRole.__table__).compile(dialect=dialect))
