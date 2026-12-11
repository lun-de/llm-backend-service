"""协作预算、深度和循环检测。"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.models.multi_agent import MultiAgentCollaboration
from app.multi_agent.core import CollaborationPolicy


class CollaborationGuardRejected(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(slots=True)
class ExecutionGuard:
    """进程内指纹只做快速保护；持久化预算仍以 Collaboration 行为准。"""

    fingerprints: dict[str, int] = field(default_factory=dict)

    @staticmethod
    def fingerprint(*, goal: str, capability: str, payload: dict) -> str:
        canonical = json.dumps(
            {"goal": goal.strip(), "capability": capability, "payload": payload},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode()).hexdigest()

    def check(
        self,
        collaboration: MultiAgentCollaboration,
        policy: CollaborationPolicy,
        *,
        task_count: int,
        depth: int,
        fingerprint: str | None = None,
    ) -> None:
        if task_count > policy.max_tasks:
            raise CollaborationGuardRejected("max_tasks_exceeded")
        if depth > policy.max_depth:
            raise CollaborationGuardRejected("max_depth_exceeded")
        if collaboration.current_round > policy.max_rounds:
            raise CollaborationGuardRejected("max_rounds_exceeded")
        if collaboration.started_at is not None:
            started_at = collaboration.started_at
            if started_at.tzinfo is None:
                started_at = started_at.replace(tzinfo=UTC)
            if (datetime.now(UTC) - started_at).total_seconds() >= policy.max_execution_seconds:
                raise CollaborationGuardRejected("max_execution_time_exceeded")
        if collaboration.execution_count >= policy.max_tasks * policy.max_attempts_per_task:
            raise CollaborationGuardRejected("max_agent_executions_exceeded")
        if collaboration.llm_call_count >= policy.max_llm_calls:
            raise CollaborationGuardRejected("max_llm_calls_exceeded")
        if collaboration.total_tokens >= policy.max_total_tokens:
            raise CollaborationGuardRejected("token_budget_exceeded")
        if (
            policy.max_estimated_cost is not None
            and float(collaboration.estimated_cost) >= policy.max_estimated_cost
        ):
            raise CollaborationGuardRejected("cost_budget_exceeded")
        if fingerprint is not None:
            count = self.fingerprints.get(fingerprint, 0) + 1
            self.fingerprints[fingerprint] = count
            if count > 2:
                raise CollaborationGuardRejected("collaboration_loop_detected")
