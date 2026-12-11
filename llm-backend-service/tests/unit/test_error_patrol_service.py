from datetime import UTC, datetime

import pytest

from app.core.config import Settings
from app.integrations.credit_log.models import CarbonLogEntry, CarbonQuery, CarbonQueryResult
from app.services.error_patrol_service import ErrorPatrolService


class FakeAdapter:
    async def search(self, request):
        return CarbonQueryResult(
            total=1,
            reduce=True,
            query="query",
            fetched_at=datetime.now(UTC),
            entries=(
                CarbonLogEntry(
                    timestamp="2026-12-01T10:00:00Z",
                    message="[ERROR] errorCode=7 orderId=123456789012",
                    region=request.region,
                    module=request.module,
                    reduce_count=1848,
                ),
            ),
        )


class FakeErrorCollection:
    def __init__(self):
        self.searches = []
        self.ingests = []

    async def error_search(self, **arguments):
        self.searches.append(arguments)
        return {"items": []}

    async def error_ingest(self, **arguments):
        self.ingests.append(arguments)
        return {"accepted": len(arguments["items"])}


@pytest.mark.asyncio
async def test_patrol_preserves_observed_count_and_pending_review():
    collection = FakeErrorCollection()
    service = ErrorPatrolService(
        settings=Settings(),
        carbon_adapters={"id": FakeAdapter()},
        error_collection=collection,
    )

    report = await service.collect_and_ingest(
        queries=[CarbonQuery(region="id", module="backstage", query='"[ERROR]"')],
        operation_id="op-1",
    )

    assert report.observed_count == 1848
    assert report.pending_review_count == 1
    assert collection.ingests[0]["items"][0]["observedCount"] == 1848
    assert collection.ingests[0]["items"][0]["reviewDecision"] == "PENDING"

