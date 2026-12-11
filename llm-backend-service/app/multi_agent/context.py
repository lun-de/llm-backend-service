"""按依赖最小化构造 Worker Agent Local Context。"""

from app.models.multi_agent import MultiAgentCollaboration, MultiAgentTask
from app.multi_agent.core import AgentDefinition, AgentLocalContext
from app.repositories.multi_agent_repository import MultiAgentRepository
from app.security.context import (
    AuthenticationContext,
    ResourceScope,
    SecurityContext,
    SecurityContextSource,
)


class AgentContextBuilder:
    def __init__(self, repository: MultiAgentRepository) -> None:
        self.repository = repository

    async def build(
        self,
        *,
        collaboration: MultiAgentCollaboration,
        task: MultiAgentTask,
        definition: AgentDefinition,
    ) -> AgentLocalContext:
        dependencies = []
        for dependency_id in await self.repository.dependency_ids(task.id):
            dependency = await self.repository.get_task(dependency_id)
            if dependency is None or dependency.output_payload is None:
                raise RuntimeError("delegation dependency is not completed")
            dependencies.append(
                {
                    "task_id": str(dependency.id),
                    "task_key": dependency.task_key,
                    "output": dependency.output_payload,
                }
            )
        snapshot = collaboration.security_snapshot
        parent = SecurityContext(
            user_id=collaboration.user_id,
            tenant_id=collaboration.tenant_id,
            request_id=str(snapshot.get("request_id") or "multi-agent-worker"),
            roles=frozenset(snapshot.get("roles", [])),
            permissions=frozenset(snapshot.get("permissions", [])),
            resource_scope=ResourceScope.model_validate(
                snapshot.get("resource_scope", {})
            ),
            authentication=AuthenticationContext(
                source=SecurityContextSource.BACKGROUND_TASK,
                issuer="multi-agent-worker",
            ),
            policy_version=int(snapshot.get("policy_version", 1)),
        )
        delegated = parent.derive(
            delegated_permissions=definition.required_permissions,
            agent_id=definition.agent_id,
        )
        return AgentLocalContext(
            collaboration_id=collaboration.id,
            task_id=task.id,
            user_id=collaboration.user_id,
            objective=task.objective,
            input_payload=task.input_payload,
            dependency_results=tuple(dependencies),
            allowed_tools=tuple(sorted(definition.allowed_tools)),
            security_context=delegated,
        )
