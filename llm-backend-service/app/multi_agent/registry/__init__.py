"""Multi-Agent 注册与查询能力。"""

from app.multi_agent.registry.bootstrap import (
    WORK_REQUEST_SCHEMA,
    WORK_RESULT_SCHEMA,
    ERROR_MESSAGE_SCHEMA,
    build_agent_registry,
)
from app.multi_agent.registry.registry import (
    AgentAlreadyRegisteredError,
    AgentNotRegisteredError,
    AgentRegistrationError,
    AgentRegistry,
)
from app.multi_agent.registry.schema_registry import (
    AgentSchemaAlreadyRegisteredError,
    AgentSchemaNotRegisteredError,
    AgentSchemaRegistry,
)

__all__ = [
    "AgentAlreadyRegisteredError",
    "AgentNotRegisteredError",
    "AgentRegistrationError",
    "AgentRegistry",
    "AgentSchemaAlreadyRegisteredError",
    "AgentSchemaNotRegisteredError",
    "AgentSchemaRegistry",
    "ERROR_MESSAGE_SCHEMA",
    "WORK_REQUEST_SCHEMA",
    "WORK_RESULT_SCHEMA",
    "build_agent_registry",
]
