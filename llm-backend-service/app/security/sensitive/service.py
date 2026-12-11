"""集中式敏感信息扫描；不把脱敏规则分散到各 Agent。"""

import re
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class SensitiveAction(StrEnum):
    ALLOW = "allow"
    MASK = "mask"
    BLOCK = "block"


class SensitiveDataFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    data_type: str
    start: int
    end: int
    action: SensitiveAction


class SensitiveScanResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    original_length: int
    masked_text: str
    findings: tuple[SensitiveDataFinding, ...]
    blocked: bool


_PATTERNS: tuple[tuple[str, re.Pattern[str], SensitiveAction], ...] = (
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", re.I), SensitiveAction.BLOCK),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{16,}", re.I), SensitiveAction.BLOCK),
    ("api_secret", re.compile(r"\b(?:api[_-]?key|access[_-]?token|password|passwd|secret)\s*[:=]\s*[^\s,;]{6,}", re.I), SensitiveAction.BLOCK),
    ("database_url", re.compile(r"\b(?:postgres(?:ql)?|mysql|redis)://[^\s]+", re.I), SensitiveAction.BLOCK),
    ("email", re.compile(r"(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])", re.I), SensitiveAction.MASK),
    ("phone", re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)"), SensitiveAction.MASK),
    ("cn_id", re.compile(r"(?<!\d)\d{6}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[0-9Xx](?!\d)"), SensitiveAction.MASK),
)


def _luhn_valid(value: str) -> bool:
    digits = [int(char) for char in value if char.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    parity = len(digits) % 2
    for index, digit in enumerate(digits):
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


class SensitiveDataScanner:
    """扫描文本并返回无原文值的 Finding；Secret 默认阻断，PII 默认脱敏。"""

    def scan(self, text: str) -> SensitiveScanResult:
        findings: list[SensitiveDataFinding] = []
        occupied: set[int] = set()
        for data_type, pattern, action in _PATTERNS:
            for match in pattern.finditer(text):
                if any(index in occupied for index in range(match.start(), match.end())):
                    continue
                findings.append(SensitiveDataFinding(
                    data_type=data_type, start=match.start(), end=match.end(), action=action
                ))
                occupied.update(range(match.start(), match.end()))
        for match in re.finditer(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)", text):
            if _luhn_valid(match.group()) and not any(
                index in occupied for index in range(match.start(), match.end())
            ):
                findings.append(SensitiveDataFinding(
                    data_type="bank_card", start=match.start(), end=match.end(),
                    action=SensitiveAction.MASK,
                ))
        findings.sort(key=lambda item: (item.start, item.end))
        masked = text
        for item in reversed(findings):
            replacement = f"[REDACTED:{item.data_type.upper()}]"
            masked = masked[: item.start] + replacement + masked[item.end :]
        return SensitiveScanResult(
            original_length=len(text),
            masked_text=masked,
            findings=tuple(findings),
            blocked=any(item.action == SensitiveAction.BLOCK for item in findings),
        )

    def protect_for_llm(self, text: str) -> str:
        """Secret 不允许发送给 LLM；可脱敏 PII 使用占位符发送。"""

        result = self.scan(text)
        if result.blocked:
            raise ValueError("content contains credentials or secrets")
        return result.masked_text
