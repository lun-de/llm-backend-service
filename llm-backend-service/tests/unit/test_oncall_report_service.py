import pytest

from app.services.oncall_report_service import OncallReportService


class FakeClient:
    async def event_search_unresolved(self, **kwargs):
        return {"items": [{"eventId": "12", "status": "OPEN", "serviceName": "backstage"}]}

    async def event_get(self, event_id):
        assert event_id == "12"
        return {
            "eventId": "12",
            "status": "OPEN",
            "serviceName": "backstage",
            "region": "id",
            "severity": "HIGH",
            "assignee": "oncall",
            "version": 3,
        }


@pytest.mark.asyncio
async def test_report_hydrates_event_details():
    report = await OncallReportService(FakeClient()).build_daily_report()
    assert "未关闭事件数：1" in report
    assert "backstage" in report
    assert "HIGH" in report

