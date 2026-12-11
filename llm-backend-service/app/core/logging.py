"""结构化 JSON 日志，并对常见密钥、密码和 Token 字段进行递归脱敏。"""

import json
import logging
from datetime import UTC, datetime
from typing import Any

from app.core.request_context import request_id_context

SENSITIVE_KEYS = {"authorization", "cookie", "openai_api_key", "api_key", "password", "token"}


def _redact(value: Any) -> Any:
    """递归遍历字典和列表，只保留非敏感字段原值。"""

    if isinstance(value, dict):
        return {
            key: "***" if key.lower() in SENSITIVE_KEYS else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    return value


class JsonFormatter(logging.Formatter):
    """把每条日志编码成一个便于日志平台采集的 JSON 对象。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id_context.get(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            payload.update(_redact(fields))
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: str) -> None:
    """统一配置根日志器与 Uvicorn 日志器，避免重复输出。"""

    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    # HTTP 访问日志已由 RequestContextMiddleware 统一记录；如果让
    # uvicorn.access 继续传播，每个请求会输出两条内容近似的日志。
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.handlers.clear()
    access_logger.propagate = False
    access_logger.disabled = True
