"""短期会话上下文组装：按完整轮次选择历史，并在 Token Budget 内截断。"""

from dataclasses import dataclass
from typing import Sequence

from app.core.exceptions import AppError
from app.core.token_estimation import HeuristicTokenEstimator, TokenEstimator
from app.llm.types import InputItem
from app.models.message import Message


@dataclass(frozen=True, slots=True)
class ContextWindow:
    """组装完成的模型输入，以及本次截断和估算结果。"""

    input: list[InputItem]
    estimated_tokens: int
    truncated_messages: int


class ContextService:
    """构建连贯的最近对话轮次，并与未来 Agent Memory 保持边界。"""

    MESSAGE_OVERHEAD = 4

    def __init__(
        self,
        *,
        max_turns: int,
        token_budget: int,
        estimator: TokenEstimator | None = None,
    ) -> None:
        self.max_turns = max_turns
        self.token_budget = token_budget
        self.estimator = estimator or HeuristicTokenEstimator()

    @staticmethod
    def text_content(text: str) -> dict[str, str]:
        return {"type": "text", "text": text}

    @staticmethod
    def message_text(message: Message) -> str:
        text = message.content.get("text")
        return text if isinstance(text, str) else ""

    def estimate_message(self, text: str) -> int:
        return self.estimator.estimate(text) + self.MESSAGE_OVERHEAD

    def _message_tokens(self, message: Message) -> int:
        return (message.token_count or self.estimator.estimate(self.message_text(message))) + self.MESSAGE_OVERHEAD

    @staticmethod
    def _group_turns(messages: Sequence[Message]) -> list[list[Message]]:
        """把 `user + 后续 assistant` 组合成不可拆分的完整轮次。"""

        turns: list[list[Message]] = []
        current: list[Message] = []
        for message in messages:
            if message.message_type != "text":
                continue
            if message.role == "user":
                if current:
                    turns.append(current)
                current = [message]
            elif message.role == "assistant" and current:
                current.append(message)
        if current:
            turns.append(current)
        return turns

    def build(
        self,
        *,
        history: Sequence[Message],
        user_message: str,
        system_prompt: str | None,
        total_history_messages: int | None = None,
    ) -> ContextWindow:
        """从最新轮次向前装入历史，遇到放不下的整轮后立即停止。"""

        # System Prompt 和当前用户消息不可截断，先确认固定内容本身可放入预算。
        fixed_tokens = self.estimate_message(user_message)
        if system_prompt:
            fixed_tokens += self.estimator.estimate(system_prompt)
        if fixed_tokens > self.token_budget:
            raise AppError(
                "CONTEXT_BUDGET_EXCEEDED",
                "The system prompt and user message exceed the context token budget",
                status_code=400,
                details={"estimated_tokens": fixed_tokens, "budget": self.token_budget},
            )

        # 只加载最近 max_turns；每次加入整轮，避免只把助手回复或用户问题发给模型。
        selected: list[Message] = []
        used = fixed_tokens
        turns = self._group_turns(history)[-self.max_turns :]
        for turn in reversed(turns):
            turn_tokens = sum(self._message_tokens(message) for message in turn)
            if used + turn_tokens > self.token_budget:
                break
            selected[0:0] = turn
            used += turn_tokens

        items: list[InputItem] = [
            {"role": message.role, "content": self.message_text(message)} for message in selected
        ]
        items.append({"role": "user", "content": user_message})
        total = total_history_messages if total_history_messages is not None else len(history)
        return ContextWindow(
            input=items,
            estimated_tokens=used,
            truncated_messages=max(0, total - len(selected)),
        )
