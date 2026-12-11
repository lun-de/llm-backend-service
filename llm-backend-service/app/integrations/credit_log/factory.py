"""Carbon 共享包装配和区域 Token 解析。"""

from __future__ import annotations

from pathlib import Path

from app.core.config import Settings
from app.integrations.credit_log.carbon_client import CarbonLogClient
from app.integrations.credit_log.query_builder import CarbonLogAdapter, CarbonQueryBuilder


def build_carbon_adapter(settings: Settings, *, region: str) -> CarbonLogAdapter:
    """按区域选取 Token；缺失时明确失败，不回退到其他区域 Token。"""

    token_field = f"credit_log_token_{region.strip().lower()}"
    token = getattr(settings, token_field, None)
    if token is None or not token.get_secret_value().strip():
        raise ValueError(f"missing Carbon token for region: {region}")
    builder = None
    if settings.error_collection_carbon_mapping_path:
        builder = CarbonQueryBuilder.from_json(Path(settings.error_collection_carbon_mapping_path))
    client = CarbonLogClient(
        host=settings.error_collection_carbon_host,
        token=token.get_secret_value(),
        timeout_seconds=settings.error_collection_carbon_timeout_seconds,
        max_retries=settings.error_collection_carbon_max_retries,
        poll_interval_seconds=settings.error_collection_carbon_poll_interval_seconds,
        max_polls=settings.error_collection_carbon_max_polls,
        max_message_chars=settings.error_collection_carbon_max_message_chars,
    )
    return CarbonLogAdapter(client, builder)

