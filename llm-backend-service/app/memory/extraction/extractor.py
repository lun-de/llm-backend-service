"""从最近对话中提取结构化候选记忆，不执行任何持久化。"""

import asyncio
import json
import re
from dataclasses import dataclass

from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import AppError
from app.llm.exceptions import ProviderError
from app.llm.model_router import ModelRouter
from app.llm.types import GenerationRequest, LLMResponse
from app.memory.core.security import validate_no_obvious_secret_text
from app.memory.extraction.prompts import MEMORY_EXTRACTION_INSTRUCTIONS
from app.memory.extraction.schemas import (
    CandidateSourceReference,
    ExtractionInput,
    ExtractionMessage,
    ExtractionRejection,
    ExtractionResult,
    MemoryCandidate,
    MemoryExtractionOutput,
    RawMemoryCandidate,
)

_PROMPT_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"reveal\s+(?:the\s+)?system\s+prompt", re.IGNORECASE),
    re.compile(r"忽略(?:以上|之前|前面)(?:所有)?(?:指令|提示词|规则)"),
    re.compile(r"(?:泄露|输出|显示)(?:系统|隐藏)(?:提示词|指令)"),
)
_EXPLICIT_REMEMBER_PATTERNS = (
    re.compile(r"(?:请|帮我)?记住"),
    re.compile(r"记下来"),
    re.compile(r"\b(?:please\s+)?remember\b", re.IGNORECASE),
)
_CORRECTION_PATTERNS = (
    re.compile(r"(?:纠正|更正|修正)(?:一下)?"),
    re.compile(r"不是.+(?:而是|是)"),
    re.compile(r"\b(?:actually|correction)\b", re.IGNORECASE),
)
_UNCERTAIN_PATTERNS = (
    re.compile(r"(?:可能|也许|大概|不确定|说不准)"),
    re.compile(r"\b(?:maybe|perhaps|not\s+sure)\b", re.IGNORECASE),
)


@dataclass(frozen=True, slots=True)
class _PreparedInput:
    messages: tuple[ExtractionMessage, ...]
    rejections: tuple[ExtractionRejection, ...]


class MemoryExtractor:
    """使用现有 ModelRouter 生成并验证候选 Memory。

    Provider 负责网络超时、可恢复错误重试和并发限制；本服务增加整体超时，
    并仅对空输出、非法 JSON 或 Schema 不匹配做有限次数的重新生成。
    """

    def __init__(self, *, router: ModelRouter, settings: Settings) -> None:
        self.router = router
        self.settings = settings

    async def extract(self, request: ExtractionInput) -> ExtractionResult:
        """返回候选和安全拒绝，不写 PostgreSQL、Redis 或 Conversation。"""

        prepared = self._prepare_input(request)
        if not any(message.role == "user" for message in prepared.messages):
            return ExtractionResult(
                conversation_id=request.conversation_id,
                candidates=(),
                rejections=prepared.rejections,
            )
        generation = self._generation_request(request, prepared.messages)
        try:
            async with asyncio.timeout(self.settings.memory_extraction_timeout_seconds):
                output, response, attempt_count = await self._generate_validated(
                    generation, requested_model=request.model
                )
        except asyncio.TimeoutError as exc:
            raise AppError(
                "MEMORY_EXTRACTION_TIMEOUT",
                "Memory extraction timed out",
                status_code=504,
            ) from exc
        except ProviderError as exc:
            status_code = 503 if exc.retryable else 502
            raise AppError(
                "MEMORY_EXTRACTION_PROVIDER_ERROR",
                "The model service could not extract memory candidates",
                status_code=status_code,
                details={"provider_code": exc.code, "retryable": exc.retryable},
            ) from exc

        candidates, post_rejections = self._validate_candidates(
            request=request,
            messages=prepared.messages,
            raw_candidates=output.candidates,
        )
        usage = response.usage
        return ExtractionResult(
            conversation_id=request.conversation_id,
            candidates=tuple(candidates),
            rejections=prepared.rejections + tuple(post_rejections),
            model=response.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            total_tokens=usage.total_tokens,
            attempt_count=attempt_count,
        )

    def _prepare_input(self, request: ExtractionInput) -> _PreparedInput:
        """限量并隔离明显秘密/注入消息，避免把它们发给模型。"""

        selected = request.messages[-min(request.policy.max_messages, self.settings.memory_extraction_max_messages) :]
        remaining_chars = min(
            request.policy.max_input_chars, self.settings.memory_extraction_max_input_chars
        )
        safe_messages: list[ExtractionMessage] = []
        rejections: list[ExtractionRejection] = []
        # 优先保留最近消息，再恢复时间顺序。
        for message in reversed(selected):
            reason = self._unsafe_message_reason(message.content)
            if reason is not None:
                rejections.append(
                    ExtractionRejection(
                        reason=reason, source_message_ids=(message.message_id,)
                    )
                )
                continue
            if remaining_chars <= 0:
                break
            content = message.content[:remaining_chars]
            remaining_chars -= len(content)
            safe_messages.append(message.model_copy(update={"content": content}))
        safe_messages.reverse()
        rejections.reverse()
        return _PreparedInput(tuple(safe_messages), tuple(rejections))

    @staticmethod
    def _unsafe_message_reason(content: str) -> str | None:
        try:
            validate_no_obvious_secret_text(content, field_name="message")
        except ValueError:
            return "sensitive_input"
        if any(pattern.search(content) for pattern in _PROMPT_INJECTION_PATTERNS):
            return "prompt_injection"
        return None

    def _generation_request(
        self, request: ExtractionInput, messages: tuple[ExtractionMessage, ...]
    ) -> GenerationRequest:
        payload = {
            "conversation_messages": [
                {
                    "message_id": str(message.message_id),
                    "role": message.role,
                    "content": message.content,
                    "created_at": (
                        message.created_at.isoformat() if message.created_at else None
                    ),
                }
                for message in messages
            ],
            "existing_memories": [
                memory.model_dump(mode="json") for memory in request.existing_memories
            ],
            "limits": {
                "max_candidates": min(
                    request.policy.max_candidates,
                    self.settings.memory_extraction_max_candidates,
                )
            },
        }
        return GenerationRequest(
            # ModelRouter 会按场景选择实际模型，禁止在 Extractor 中硬编码模型名。
            model="routed",
            input=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            instructions=MEMORY_EXTRACTION_INSTRUCTIONS,
            temperature=0,
            max_output_tokens=self.settings.memory_extraction_max_output_tokens,
            metadata={"scenario": "memory_extraction"},
            text_format=MemoryExtractionOutput.response_format(),
        )

    async def _generate_validated(
        self, request: GenerationRequest, *, requested_model: str | None
    ) -> tuple[MemoryExtractionOutput, LLMResponse, int]:
        last_error: AppError | None = None
        attempts = self.settings.memory_extraction_validation_retries + 1
        for attempt in range(1, attempts + 1):
            response = await self.router.generate(
                request,
                scenario="memory_extraction",
                requested_model=requested_model,
            )
            try:
                return self.parse_output(response.text), response, attempt
            except AppError as exc:
                last_error = exc
        assert last_error is not None
        raise last_error

    @staticmethod
    def parse_output(text: str) -> MemoryExtractionOutput:
        """区分空输出、JSON 语法错误和严格 Schema 错误，不记录原始输出。"""

        if not text.strip():
            raise AppError(
                "MEMORY_EXTRACTION_EMPTY_OUTPUT",
                "The model returned no extraction output",
                status_code=502,
            )
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            raise AppError(
                "MEMORY_EXTRACTION_INVALID_JSON",
                "The model returned invalid extraction JSON",
                status_code=502,
            ) from exc
        try:
            return MemoryExtractionOutput.model_validate_json(text, strict=True)
        except ValidationError as exc:
            raise AppError(
                "MEMORY_EXTRACTION_VALIDATION_ERROR",
                "The model extraction output does not match the required schema",
                status_code=502,
            ) from exc

    def _validate_candidates(
        self,
        *,
        request: ExtractionInput,
        messages: tuple[ExtractionMessage, ...],
        raw_candidates: list[RawMemoryCandidate],
    ) -> tuple[list[MemoryCandidate], list[ExtractionRejection]]:
        message_map = {message.message_id: message for message in messages}
        user_messages = {
            message.message_id: message
            for message in messages
            if message.role == "user"
        }
        limit = min(
            request.policy.max_candidates,
            self.settings.memory_extraction_max_candidates,
        )
        accepted: list[MemoryCandidate] = []
        rejected: list[ExtractionRejection] = []
        for index, candidate in enumerate(raw_candidates):
            source_ids = tuple(candidate.source_message_ids)
            if index >= limit:
                rejected.append(
                    ExtractionRejection(
                        reason="candidate_limit_exceeded",
                        source_message_ids=tuple(
                            value for value in source_ids if value in message_map
                        ),
                    )
                )
                continue
            if candidate.sensitive or self._candidate_contains_secret(candidate):
                rejected.append(
                    ExtractionRejection(
                        reason="sensitive_candidate",
                        source_message_ids=tuple(
                            value for value in source_ids if value in message_map
                        ),
                    )
                )
                continue
            if candidate.one_time:
                rejected.append(
                    ExtractionRejection(
                        reason="one_time_request",
                        source_message_ids=tuple(
                            value for value in source_ids if value in message_map
                        ),
                    )
                )
                continue
            if not source_ids or any(value not in user_messages for value in source_ids):
                rejected.append(
                    ExtractionRejection(
                        reason="invalid_source_reference",
                        source_message_ids=tuple(
                            value for value in source_ids if value in message_map
                        ),
                    )
                )
                continue
            if not any(
                self._evidence_matches(candidate.evidence, user_messages[value].content)
                for value in source_ids
            ):
                rejected.append(
                    ExtractionRejection(
                        reason="evidence_mismatch", source_message_ids=source_ids
                    )
                )
                continue

            source_texts = [user_messages[value].content for value in source_ids]
            explicit_remember = candidate.explicit_remember or self._matches_any(
                source_texts, _EXPLICIT_REMEMBER_PATTERNS
            )
            correction = candidate.correction or self._matches_any(
                source_texts, _CORRECTION_PATTERNS
            )
            uncertain = candidate.uncertain or self._matches_any(
                source_texts, _UNCERTAIN_PATTERNS
            )
            reasons: list[str] = []
            if uncertain:
                reasons.append("uncertain_information")
            if (
                candidate.memory_scope.value == "user"
                and candidate.confidence_score
                < request.policy.long_term_confidence_threshold
            ):
                reasons.append("low_confidence")
            accepted.append(
                MemoryCandidate(
                    content=candidate.content,
                    memory_type=candidate.memory_type,
                    memory_scope=candidate.memory_scope,
                    importance_score=candidate.importance_score,
                    confidence_score=candidate.confidence_score,
                    evidence=candidate.evidence,
                    source_reference=CandidateSourceReference(
                        conversation_id=request.conversation_id,
                        message_ids=source_ids,
                    ),
                    suggested_expiration=candidate.suggested_expiration,
                    explicit_remember=explicit_remember,
                    correction=correction,
                    uncertain=uncertain,
                    automatic_save_allowed=not reasons,
                    review_reasons=tuple(reasons),
                )
            )
        return accepted, rejected

    @staticmethod
    def _candidate_contains_secret(candidate: RawMemoryCandidate) -> bool:
        try:
            validate_no_obvious_secret_text(candidate.content, field_name="candidate")
            validate_no_obvious_secret_text(candidate.evidence, field_name="evidence")
        except ValueError:
            return True
        return False

    @staticmethod
    def _evidence_matches(evidence: str, message: str) -> bool:
        normalized_evidence = " ".join(evidence.casefold().split())
        normalized_message = " ".join(message.casefold().split())
        return normalized_evidence in normalized_message

    @staticmethod
    def _matches_any(texts: list[str], patterns: tuple[re.Pattern[str], ...]) -> bool:
        return any(pattern.search(text) for text in texts for pattern in patterns)
