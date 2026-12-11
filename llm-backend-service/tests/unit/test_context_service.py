from uuid import uuid4

import pytest

from app.core.exceptions import AppError
from app.models.message import Message
from app.services.context_service import ContextService


class WordEstimator:
    def estimate(self, text: str) -> int:
        return max(1, len(text.split()))


def message(role: str, text: str, tokens: int = 1) -> Message:
    return Message(
        id=uuid4(),
        conversation_id=uuid4(),
        role=role,
        content={"type": "text", "text": text},
        message_type="text",
        token_count=tokens,
    )


def test_context_uses_recent_complete_turns() -> None:
    service = ContextService(max_turns=2, token_budget=100, estimator=WordEstimator())
    history = [
        message("user", "u1"),
        message("assistant", "a1"),
        message("user", "u2"),
        message("assistant", "a2"),
        message("user", "u3"),
        message("assistant", "a3"),
    ]

    result = service.build(
        history=history,
        user_message="u4",
        system_prompt="system",
        total_history_messages=6,
    )

    assert [item["content"] for item in result.input] == ["u2", "a2", "u3", "a3", "u4"]
    assert result.truncated_messages == 2


def test_context_stops_at_turn_that_exceeds_budget() -> None:
    service = ContextService(max_turns=3, token_budget=18, estimator=WordEstimator())
    history = [
        message("user", "older", 1),
        message("assistant", "older reply", 1),
        message("user", "large", 20),
        message("assistant", "large reply", 20),
    ]

    result = service.build(history=history, user_message="now", system_prompt=None)

    assert result.input == [{"role": "user", "content": "now"}]
    assert result.truncated_messages == 4


def test_context_rejects_fixed_content_above_budget() -> None:
    service = ContextService(max_turns=1, token_budget=8, estimator=WordEstimator())

    with pytest.raises(AppError, match="exceed") as captured:
        service.build(
            history=[],
            user_message="one two three four five",
            system_prompt="one two three four",
        )

    assert captured.value.code == "CONTEXT_BUDGET_EXCEEDED"


def test_context_ignores_structured_tool_audit_messages() -> None:
    service = ContextService(max_turns=2, token_budget=100, estimator=WordEstimator())
    user = message("user", "question")
    tool_call = message("assistant", "")
    tool_call.message_type = "tool_call"
    tool_result = message("tool", "")
    tool_result.message_type = "tool_result"
    assistant = message("assistant", "answer")

    result = service.build(
        history=[user, tool_call, tool_result, assistant],
        user_message="next",
        system_prompt=None,
        total_history_messages=2,
    )

    assert [item["content"] for item in result.input] == ["question", "answer", "next"]
