"""生产错误巡检编排：Carbon -> 归集 -> error_search -> PENDING ingest。

该服务刻意不调用 error_review 或 event_* 写操作。新错误签名会停留在 PENDING，
由值班人员确认后再进入事件流程，满足人工确认要求。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from app.core.config import Settings
from app.integrations.credit_log.models import CarbonQuery
from app.integrations.credit_log.query_builder import CarbonLogAdapter
from app.integrations.credit_log.reducer import reduce_entries
from app.integrations.mcp.error_collection_client import ErrorCollectionMcpClient


@dataclass(frozen=True, slots=True)
class ErrorPatrolReport:
    operation_id: str
    queried_regions: tuple[str, ...]
    # Carbon 实际返回的日志行数。reduce 开启时这是“聚合行数”，不是错误发生总次数。
    fetched_entry_count: int
    # Carbon reduce 后按稳定指纹归并出的唯一错误数。
    issue_count: int
    # 所有归并问题的 observedCount 累加值，表示日志中错误发生的总次数。
    observed_count: int
    existing_signatures: int
    # 本次归集发现、但错误收集系统中尚不存在的唯一指纹数。
    new_signatures: int
    pending_review_count: int
    # 当前巡检阶段不会自动创建/重开事件；审核为 ACTION_REQUIRED 后才由错误收集系统处理。
    reopened_events: int
    ingest_result: Any


class ErrorPatrolService:
    def __init__(
        self,
        *,
        settings: Settings,
        carbon_adapters: dict[str, CarbonLogAdapter],
        error_collection: ErrorCollectionMcpClient,
    ) -> None:
        self.settings = settings
        self.carbon_adapters = carbon_adapters
        self.error_collection = error_collection

    async def collect_and_ingest(
        self,
        *,
        queries: list[CarbonQuery],
        operation_id: str | None = None,
        dry_run: bool = False,
    ) -> ErrorPatrolReport:
        if not queries:
            raise ValueError("at least one Carbon query is required")
        operation = operation_id or str(uuid4())
        issues = []
        fetched_entry_count = 0
        for request in queries:
            adapter = self.carbon_adapters.get(request.region.strip().lower())
            if adapter is None:
                raise ValueError(f"Carbon adapter is not configured for region: {request.region}")
            result = await adapter.search(request)
            fetched_entry_count += len(result.entries)
            issues.extend(reduce_entries(result.entries))

        # 跨查询/区域再次归并，避免同一错误在批量提交中重复占用 item 配额。
        merged: dict[str, Any] = {}
        for issue in issues:
            previous = merged.get(issue.fingerprint)
            if previous is None:
                merged[issue.fingerprint] = issue
            else:
                previous.count += issue.count
                previous.source_entry_count += issue.source_entry_count
                previous.modules.update(issue.modules)
                previous.samples.extend(item for item in issue.samples if item not in previous.samples)
                previous.trace_ids.update(issue.trace_ids)
                previous.first_seen = min(previous.first_seen, issue.first_seen)
                previous.last_seen = max(previous.last_seen, issue.last_seen)

        ingest_items: list[dict[str, Any]] = []
        existing_count = 0
        for issue in merged.values():
            # dry-run 只禁止写入，不禁止读取；只有这样预演结果才能准确告诉
            # 值班人员哪些是新增指纹、哪些已经存在。
            search_result = await self.error_collection.error_search(
                fingerprint=issue.fingerprint_hash,
                page=1,
                pageSize=1,
            )
            if self._has_items(search_result):
                existing_count += 1
            sample = issue.samples[0] if issue.samples else issue.fingerprint
            ingest_items.append(
                {
                    "fingerprintVersion": "sha256-v1",
                    "fingerprint": issue.fingerprint_hash,
                    "sourceSystem": "carbon",
                    "idempotencyKey": self._idempotency_key(issue.fingerprint_hash, operation),
                    "occurredAt": issue.last_seen or datetime.now(UTC).isoformat(),
                    "serviceName": next(iter(issue.modules), "unknown"),
                    "moduleName": next(iter(issue.modules), "unknown"),
                    "environment": "live",
                    "region": issue.region,
                    "exceptionType": None,
                    "normalizedMessage": sample,
                    "rawMessage": sample[:10_000],
                    "stackTrace": None,
                    "traceId": next(iter(issue.trace_ids), None),
                    "requestId": None,
                    "podName": None,
                    "severity": "ERROR",
                    # 关键字段：保存 Carbon reduce 后的真实量级。
                    "observedCount": issue.observed_count,
                    "reviewDecision": "PENDING",
                    "reviewReason": "Awaiting human review",
                    "reviewOperationId": operation,
                }
            )

        ingest_results: list[Any] = []
        if not dry_run:
            for start in range(0, len(ingest_items), 200):
                ingest_results.append(await self.error_collection.error_ingest(
                    items=ingest_items[start : start + 200],
                    operation_id=operation,
                ))
        ingest_result = self._aggregate_ingest_results(ingest_results)
        return ErrorPatrolReport(
            operation_id=operation,
            queried_regions=tuple(sorted({query.region.lower() for query in queries})),
            fetched_entry_count=fetched_entry_count,
            issue_count=len(ingest_items),
            observed_count=sum(item["observedCount"] for item in ingest_items),
            existing_signatures=existing_count,
            new_signatures=max(0, len(ingest_items) - existing_count),
            pending_review_count=0 if dry_run else len(ingest_items),
            reopened_events=0,
            ingest_result=ingest_result,
        )

    @staticmethod
    def _idempotency_key(fingerprint: str, operation_id: str) -> str:
        return hashlib.sha256(f"{operation_id}:{fingerprint}".encode()).hexdigest()

    @staticmethod
    def _has_items(value: Any) -> bool:
        if isinstance(value, dict):
            for key in ("items", "content", "errors", "signatures"):
                item = value.get(key)
                if isinstance(item, list) and item:
                    return True
            return bool(value.get("total"))
        return isinstance(value, list) and bool(value)

    @staticmethod
    def _aggregate_ingest_results(values: list[Any]) -> Any:
        """合并多批 error_ingest 结果，避免只返回最后一批的统计。"""

        if not values:
            return None
        if not all(isinstance(value, dict) for value in values):
            return values[-1]
        summary = {"total": 0, "success": 0, "duplicate": 0, "failed": 0}
        items: list[Any] = []
        for value in values:
            for key in summary:
                number = value.get(key)
                if isinstance(number, int):
                    summary[key] += number
            batch_items = value.get("items")
            if isinstance(batch_items, list):
                items.extend(batch_items)
        if items:
            summary["items"] = items
        return summary

