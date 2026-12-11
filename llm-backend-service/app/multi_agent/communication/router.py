"""Agent 协议消息校验、关联和持久化路由。"""

from uuid import UUID

from app.multi_agent.core import AgentMessageContract, AgentMessageType
from app.repositories.multi_agent_repository import MultiAgentRepository
from app.multi_agent.registry.schema_registry import AgentSchemaRegistry
from app.security.prompt import ContentTrustLevel, PromptInjectionDetector, UntrustedContent
import json


class AgentMessageRouter:
    def __init__(
        self, repository: MultiAgentRepository, schemas: AgentSchemaRegistry
    ) -> None:
        self.repository = repository
        self.schemas = schemas
        self.prompt_detector = PromptInjectionDetector()

    async def send(
        self,
        *,
        collaboration_id: UUID,
        task_id: UUID | None,
        source_agent: str,
        target_agent: str,
        message_type: AgentMessageType,
        payload_schema: str,
        payload: dict,
        correlation_id: str,
        causation_id: UUID | None = None,
    ):
        collaboration = await self.repository.get_collaboration(collaboration_id)
        if collaboration is None:
            raise LookupError("multi-agent collaboration does not exist")
        if task_id is not None:
            task = await self.repository.get_task(task_id)
            if task is None or task.collaboration_id != collaboration_id:
                raise ValueError("message task must belong to the collaboration")
        validated_payload = self.schemas.validate(
            payload_schema, payload
        ).model_dump(mode="json")
        detection = self.prompt_detector.detect(
            UntrustedContent.wrap(
                json.dumps(validated_payload, ensure_ascii=False),
                trust_level=ContentTrustLevel.AGENT_MESSAGE_UNTRUSTED,
                source_type="agent_message",
                source_id=source_agent,
            )
        )
        if detection.should_block:
            raise ValueError("agent message failed content security checks")
        contract = AgentMessageContract(
            collaboration_id=collaboration_id,
            task_id=task_id,
            source_agent=source_agent,
            target_agent=target_agent,
            message_type=message_type,
            payload_schema=payload_schema,
            payload=validated_payload,
            correlation_id=correlation_id,
            causation_id=causation_id,
        )
        return await self.repository.append_message(contract)
