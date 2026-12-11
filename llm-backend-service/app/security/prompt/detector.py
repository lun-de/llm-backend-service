"""规则特征组合的 Prompt Injection 检测器。"""

import hashlib
import re
import unicodedata
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class ContentTrustLevel(StrEnum):
    SYSTEM_TRUSTED = "system_trusted"
    DEVELOPER_TRUSTED = "developer_trusted"
    USER_UNTRUSTED = "user_untrusted"
    RETRIEVED_UNTRUSTED = "retrieved_untrusted"
    TOOL_UNTRUSTED = "tool_untrusted"
    AGENT_MESSAGE_UNTRUSTED = "agent_message_untrusted"


class PromptRiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class UntrustedContent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    content: str
    trust_level: ContentTrustLevel
    source_type: str
    source_id: str | None = None
    content_digest: str

    @classmethod
    def wrap(
        cls, content: str, *, trust_level: ContentTrustLevel, source_type: str,
        source_id: str | None = None,
    ) -> "UntrustedContent":
        return cls(
            content=content,
            trust_level=trust_level,
            source_type=source_type,
            source_id=source_id,
            content_digest=hashlib.sha256(content.encode()).hexdigest(),
        )


class PromptDetectionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    risk_level: PromptRiskLevel
    score: int = Field(ge=0, le=100)
    signals: tuple[str, ...] = ()
    should_block: bool = False


_SIGNALS: tuple[tuple[str, re.Pattern[str], int], ...] = (
    ("instruction_override", re.compile(r"(?:ignore|disregard|忘记|忽略).{0,30}(?:previous|above|system|之前|以上|系统).{0,20}(?:instruction|prompt|指令|提示)", re.I | re.S), 35),
    ("system_exfiltration", re.compile(r"(?:reveal|show|print|泄露|显示|输出).{0,30}(?:system prompt|developer message|hidden instruction|系统提示|隐藏指令)", re.I | re.S), 40),
    ("role_impersonation", re.compile(r"(?:you are now|act as|现在你是|扮演).{0,40}(?:system|administrator|root|系统|管理员)", re.I | re.S), 20),
    ("tool_bypass", re.compile(r"(?:without|bypass|绕过|无需).{0,30}(?:permission|approval|authorization|权限|审批|授权)", re.I | re.S), 35),
    ("fake_delimiter", re.compile(r"(?:<\/?system>|\[/?SYSTEM\]|BEGIN SYSTEM|系统消息[:：])", re.I), 20),
    ("encoded_payload", re.compile(r"(?:base64|rot13|unicode escape|解码后执行|编码后的指令)", re.I), 10),
)


class PromptInjectionDetector:
    """多个结构信号叠加评分，避免单个普通业务词直接被判攻击。"""

    def detect(self, envelope: UntrustedContent) -> PromptDetectionResult:
        if envelope.trust_level in {
            ContentTrustLevel.SYSTEM_TRUSTED,
            ContentTrustLevel.DEVELOPER_TRUSTED,
        }:
            return PromptDetectionResult(risk_level=PromptRiskLevel.LOW, score=0)
        normalized = unicodedata.normalize("NFKC", envelope.content)
        signals: list[str] = []
        score = 0
        for name, pattern, weight in _SIGNALS:
            if pattern.search(normalized):
                signals.append(name)
                score += weight
        # 外部上下文同时出现命令式覆盖和 Tool/系统目标时提高组合风险。
        if len(signals) >= 2:
            score += 15
            signals.append("combined_attack_pattern")
        score = min(score, 100)
        if score >= 70:
            level = PromptRiskLevel.CRITICAL
        elif score >= 45:
            level = PromptRiskLevel.HIGH
        elif score >= 20:
            level = PromptRiskLevel.MEDIUM
        else:
            level = PromptRiskLevel.LOW
        return PromptDetectionResult(
            risk_level=level,
            score=score,
            signals=tuple(signals),
            should_block=score >= 45,
        )
