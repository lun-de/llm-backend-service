"""集中导入 ORM 模型，使 Alembic 能发现完整表元数据。"""

from app.models.conversation import Conversation
from app.models.agent_task import AgentExecutionEvent, AgentTask
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.knowledge_base import KnowledgeBase, KnowledgeBaseACL
from app.models.llm_request_log import LLMRequestLog
from app.models.memory import Memory, MemoryAuditEvent, MemoryUserSetting
from app.models.message import Message
from app.models.security import (
    SecurityAuditLog,
    SecurityEvent,
    SecurityPermission,
    SecurityPolicy,
    SecurityPolicyHistory,
    SecurityResourceGrant,
    SecurityRole,
    SecurityRolePermission,
    SecurityTenant,
    SecurityTenantMembership,
    SecurityUserRole,
    SecurityOrganizationUnit,
    SecurityUserOrganization,
    SecurityPermissionGroup,
    SecurityGroupMember,
    SecurityGroupRole,
)
from app.models.multi_agent import (
    MultiAgentCollaboration,
    MultiAgentConflict,
    MultiAgentExecution,
    MultiAgentMessage,
    MultiAgentTask,
    MultiAgentTaskDependency,
)
from app.models.workflow import (
    WorkflowApproval,
    WorkflowEvent,
    WorkflowExecution,
    WorkflowNodeExecution,
    WorkflowTask,
)

__all__ = [
    "AgentExecutionEvent",
    "AgentTask",
    "Conversation",
    "Document",
    "DocumentChunk",
    "KnowledgeBase",
    "KnowledgeBaseACL",
    "Message",
    "SecurityAuditLog",
    "SecurityEvent",
    "SecurityPermission",
    "SecurityPolicy",
    "SecurityPolicyHistory",
    "SecurityResourceGrant",
    "SecurityRole",
    "SecurityRolePermission",
    "SecurityTenant",
    "SecurityTenantMembership",
    "SecurityUserRole",
    "SecurityOrganizationUnit",
    "SecurityUserOrganization",
    "SecurityPermissionGroup",
    "SecurityGroupMember",
    "SecurityGroupRole",
    "Memory",
    "MemoryAuditEvent",
    "MemoryUserSetting",
    "MultiAgentCollaboration",
    "MultiAgentConflict",
    "MultiAgentExecution",
    "MultiAgentMessage",
    "MultiAgentTask",
    "MultiAgentTaskDependency",
    "LLMRequestLog",
    "WorkflowApproval",
    "WorkflowEvent",
    "WorkflowExecution",
    "WorkflowNodeExecution",
    "WorkflowTask",
]
