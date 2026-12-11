"""Memory Core 的最小秘密数据防线。

这不是 Phase 11.4 的完整敏感信息分类器；它用于阻止最明显的凭据被直接构造成
Memory 对象。后续分类阶段仍必须执行更完整的安全策略。
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

_SECRET_KEY_PARTS = frozenset(
    {
        "api_key",
        "apikey",
        "access_token",
        "authorization",
        "cookie",
        "password",
        "private_key",
        "refresh_token",
        "secret",
        "token",
    }
)
_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", re.IGNORECASE),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{16,}", re.IGNORECASE),
    re.compile(
        r"\b(?:api[_-]?key|password|passwd|secret|access[_-]?token)\s*[:=]\s*\S{6,}",
        re.IGNORECASE,
    ),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
)


def validate_no_obvious_secret_text(value: str, *, field_name: str) -> str:
    """拒绝常见凭据格式；返回原值便于 Pydantic validator 组合。"""

    if any(pattern.search(value) for pattern in _SECRET_PATTERNS):
        raise ValueError(f"{field_name} must not contain credentials or secrets")
    return value


def validate_no_secret_keys(value: Any, *, path: str = "structured_data") -> Any:
    """递归拒绝 JSON 中明显用于承载秘密的字段名。"""

    if isinstance(value, Mapping):
        for key, item in value.items():
            normalized = str(key).strip().lower().replace("-", "_")
            if normalized in _SECRET_KEY_PARTS:
                raise ValueError(f"{path} must not contain secret-bearing keys")
            validate_no_secret_keys(item, path=f"{path}.{normalized}")
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for index, item in enumerate(value):
            validate_no_secret_keys(item, path=f"{path}[{index}]")
    elif isinstance(value, str):
        validate_no_obvious_secret_text(value, field_name=path)
    return value
