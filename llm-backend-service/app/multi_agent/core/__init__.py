"""Multi-Agent 稳定领域契约。"""

from app.multi_agent.core.schemas import (
    AgentCitation,
    AgentErrorMessagePayload,
    AgentWorkRequest,
    AgentWorkResult,
)
from app.multi_agent.core.contracts import (
    AgentMessageContract,
    CollaborationPolicy,
    DelegationPlan,
    DelegationTaskSpec,
    ReviewDecision,
)
from app.multi_agent.core.enums import (
    AgentExecutionStatus,
    AgentMessageType,
    CollaborationStatus,
    ConflictStatus,
    DelegationTaskStatus,
)
from app.multi_agent.core.lifecycle import InvalidMultiAgentTransition
from app.multi_agent.core.state import AgentLocalContext, MultiAgentState, TaskResultRef
from app.multi_agent.core.types import (
    AgentAvailability,
    AgentDefinition,
    AgentLifecycleStatus,
    AgentMetadata,
    AgentPermissionContext,
    AgentPermissionPolicy,
)

__all__ = [
    "AgentAvailability",
    "AgentExecutionStatus",
    "AgentErrorMessagePayload",
    "AgentLocalContext",
    "AgentMessageContract",
    "AgentMessageType",
    "AgentCitation",
    "AgentDefinition",
    "AgentLifecycleStatus",
    "AgentMetadata",
    "AgentPermissionContext",
    "AgentPermissionPolicy",
    "AgentWorkRequest",
    "AgentWorkResult",
    "CollaborationPolicy",
    "CollaborationStatus",
    "ConflictStatus",
    "DelegationPlan",
    "DelegationTaskSpec",
    "DelegationTaskStatus",
    "InvalidMultiAgentTransition",
    "MultiAgentState",
    "ReviewDecision",
    "TaskResultRef",
]
