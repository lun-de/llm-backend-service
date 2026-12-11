from app.integrations.credit_log.models import CarbonLogEntry, CarbonQuery
from app.integrations.credit_log.query_builder import CarbonQueryBuilder
from app.integrations.credit_log.reducer import reduce_entries


def test_reduce_uses_carbon_observed_count_and_sha256() -> None:
    entries = [
        CarbonLogEntry(
            timestamp="2026-12-01T10:00:00Z",
            message="[ERROR] payment errorCode=42 orderId=123456789012",
            region="id",
            module="backstage",
            reduce_count=1848,
        ),
        CarbonLogEntry(
            timestamp="2026-12-01T10:01:00Z",
            message="[ERROR] payment errorCode=42 orderId=999999999999",
            region="id",
            module="backstage",
            reduce_count=2,
        ),
    ]

    issues = reduce_entries(entries)

    assert len(issues) == 1
    assert issues[0].observed_count == 1850
    assert len(issues[0].fingerprint_hash) == 64


def test_query_builder_adds_region_az_and_reduce() -> None:
    builder = CarbonQueryBuilder(
        {
            "modules": {
                "backstage": {
                    "regions": {
                        "id": {
                            "main": {
                                "error_mode": "text",
                                "default_not": ["health check"],
                                "az": "ap-id-1-private-g",
                            }
                        }
                    }
                }
            }
        }
    )
    query = builder.build(CarbonQuery(region="id", module="backstage", start_time="2026-12-01 00:00:00", end_time="2026-12-01 01:00:00"))
    assert '"[ERROR]"' in query
    assert 'not "health check"' in query
    assert '@az = "ap-id-1-private-g"' in query
    assert '@cid = "id"' in query
    assert query.endswith("|reduce")

