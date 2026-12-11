import json
import logging

from app.core.logging import JsonFormatter, configure_logging


def test_json_formatter_redacts_sensitive_fields() -> None:
    record = logging.LogRecord("test", logging.INFO, __file__, 1, "hello", (), None)
    record.fields = {"authorization": "Bearer secret", "nested": {"password": "secret"}}
    payload = json.loads(JsonFormatter().format(record))
    assert payload["authorization"] == "***"
    assert payload["nested"]["password"] == "***"


def test_configure_logging_disables_duplicate_uvicorn_access_log() -> None:
    configure_logging("INFO")
    access_logger = logging.getLogger("uvicorn.access")
    assert access_logger.disabled is True
    assert access_logger.propagate is False
    assert access_logger.handlers == []
