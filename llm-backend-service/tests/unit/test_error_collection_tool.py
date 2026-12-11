from app.core.config import Settings
from app.tools.business import business_tool_definitions
from datetime import datetime
from zoneinfo import ZoneInfo

from app.tools.business.error_collection_tools import (
    ErrorPatrolArguments,
    _normalize_time,
    _normalize_patrol_arguments,
)


class FakeClient:
    pass


def test_error_collection_patrol_tool_is_registered_when_mcp_is_enabled():
    definitions = business_tool_definitions(
        error_collection_client=FakeClient(),
        settings=Settings(),
    )
    names = {definition.name for definition in definitions}
    assert "error_collection_patrol" in names
    patrol = next(item for item in definitions if item.name == "error_collection_patrol")
    assert "error:collect" in patrol.required_permissions
    assert patrol.arguments_model.model_json_schema()["properties"]["regions"]


def test_patrol_arguments_normalize_qwen_region_module_and_relative_time():
    regions, modules, start_time, end_time = _normalize_patrol_arguments(
        ErrorPatrolArguments(
            regions=["backstage"],
            modules=["ID"],
            startTime="today 00:00",
            endTime="now",
        )
    )

    assert regions == ["id"]
    assert modules == ["backstage"]
    assert start_time.startswith("2026-") and "T00:00:00" in start_time
    assert "T" in end_time and "+08:00" in end_time


def test_normalize_time_supports_chinese_rolling_hours():
    now = datetime(2026, 12, 2, 17, 0, tzinfo=ZoneInfo("Asia/Shanghai"))

    assert _normalize_time("近3个小时", now=now) == "2026-12-02T14:00:00+08:00"
    assert _normalize_time("最近 3 小时", now=now) == "2026-12-02T14:00:00+08:00"
    assert _normalize_time("过去3小时", now=now) == "2026-12-02T14:00:00+08:00"


def test_normalize_time_supports_model_english_relative_hours():
    now = datetime(2026, 12, 2, 17, 0, tzinfo=ZoneInfo("Asia/Shanghai"))

    assert _normalize_time("3 hours ago", now=now) == "2026-12-02T14:00:00+08:00"
    assert _normalize_time("last 3 hours", now=now) == "2026-12-02T14:00:00+08:00"


def test_patrol_arguments_normalize_recent_hours_from_model_payload():
    regions, modules, start_time, end_time = _normalize_patrol_arguments(
        ErrorPatrolArguments(
            regions=["id"],
            modules=["ID"],
            startTime="近3个小时",
            endTime="now",
        )
    )

    assert regions == ["id"]
    assert modules == ["all"]
    assert start_time.endswith("+08:00")
    assert end_time.endswith("+08:00")

