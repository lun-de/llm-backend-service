"""Agent State 持久化编码、脱敏和大小限制。"""

import json
from typing import Any

from app.agent.core import AgentEvent, AgentState
from app.agent.persistence.exceptions import AgentStateTooLargeError

MAX_STATE_BYTES = 1 * 1024 * 1024
MAX_EVENT_DATA_BYTES = 16 * 1024

_SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "cookie",
        "api_key",
        "openai_api_key",
        "password",
        "secret",
        "token",
        "thought",
        "thoughts",
        "reasoning",
        "chain_of_thought",
        "chain-of-thought",
    }
)


class AgentStateCodec:
    """把领域快照转换为 JSON，并在数据库边界再次执行防御性脱敏。"""

    @classmethod
    def encode_state(cls, state: AgentState) -> dict[str, Any]:
        payload = state.model_dump(mode="json", exclude={"execution_events"})
        # 事件使用独立表保存，快照中保留空数组便于读取时重建完整 AgentState。
        payload["execution_events"] = []
        sanitized = cls._sanitize(payload)
        cls._require_size(sanitized, MAX_STATE_BYTES, "agent state")
        return sanitized

    @classmethod
    def encode_event_data(cls, event: AgentEvent) -> dict[str, Any]:
        sanitized = cls._sanitize(event.data)
        cls._require_size(sanitized, MAX_EVENT_DATA_BYTES, "agent event data")
        return sanitized

    @classmethod
    def _sanitize(cls, value: Any) -> Any:
        if isinstance(value, dict):
            return {
                str(key): (
                    "***"
                    if str(key).casefold() in _SENSITIVE_KEYS
                    else cls._sanitize(item)
                )
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [cls._sanitize(item) for item in value]
        return value

    @staticmethod
    def _require_size(value: Any, limit: int, label: str) -> None:
        size = len(
            json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        )
        if size > limit:
            raise AgentStateTooLargeError(f"{label} exceeds the persistence limit")
