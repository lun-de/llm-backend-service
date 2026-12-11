"""Carbon OpenAPI 异步客户端。

只返回结构化数据，不输出 Token 和完整原始日志；生产调用由上层 Workflow 控制范围。
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import httpx

from app.integrations.credit_log.models import CarbonLogEntry, CarbonQueryResult


class CarbonClientError(RuntimeError):
    """Carbon HTTP、任务状态或响应协议错误。"""


class CarbonLogClient:
    def __init__(
        self,
        *,
        host: str,
        token: str,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        poll_interval_seconds: float = 1.0,
        max_polls: int = 180,
        max_message_chars: int = 10_000,
    ) -> None:
        if not host.strip() or not token.strip():
            raise ValueError("Carbon host and token are required")
        self.host = host.rstrip("/")
        self._token = token
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.poll_interval_seconds = poll_interval_seconds
        self.max_polls = max_polls
        self.max_message_chars = max_message_chars

    async def search(
        self,
        *,
        query: str,
        limit: int = 500,
        reduce: bool = True,
        applications: list[str] | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
    ) -> CarbonQueryResult:
        """提交搜索任务并等待完成。"""

        payload = {"query": query, "offset": 0, "limit": limit, "blocking": False}
        if applications:
            payload["applications"] = applications
        if start_time:
            payload["start_time"] = start_time
        if end_time:
            payload["end_time"] = end_time
        job = await self._request("POST", "/openapi/v2/search/jobs", json=payload)
        job_id = job.get("id")
        if not job_id:
            raise CarbonClientError("Carbon response did not include a job id")
        result: dict[str, Any] | None = None
        for index in range(self.max_polls):
            result = await self._request(
                "GET",
                f"/openapi/v2/search/jobs/{job_id}",
                params={"offset": 0, "limit": limit, "blocking": "false"},
            )
            state = str(result.get("state", "")).upper()
            if state == "DONE":
                break
            if state in {"FAILED", "CANCELLED"}:
                raise CarbonClientError(f"Carbon search job failed: {state}")
            if state != "RUNNING":
                raise CarbonClientError("Carbon returned an unknown search state")
            await asyncio.sleep(self.poll_interval_seconds)
        else:
            raise CarbonClientError("Carbon search job polling timed out")

        entries = tuple(self._entry(item) for item in (result or {}).get("entries", []))
        total = int((result or {}).get("totalSize") or (result or {}).get("total_size") or len(entries))
        return CarbonQueryResult(
            total=total,
            entries=entries,
            reduce=reduce,
            query=query,
            fetched_at=datetime.now(UTC),
        )

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    response = await client.request(
                        method,
                        f"{self.host}{path}",
                        headers={"Content-Type": "application/json", "x-openapi-key": self._token},
                        **kwargs,
                    )
                if response.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                    await asyncio.sleep(0.3 * (2**attempt))
                    continue
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, dict):
                    raise CarbonClientError("Carbon response must be a JSON object")
                return data
            except (httpx.HTTPError, ValueError, CarbonClientError) as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    break
                await asyncio.sleep(0.3 * (2**attempt))
        raise CarbonClientError("Carbon request failed") from last_error

    def _entry(self, value: Any) -> CarbonLogEntry:
        if not isinstance(value, dict):
            raise CarbonClientError("Carbon entry must be an object")
        message = str(value.get("@message") or value.get("@template") or "")[: self.max_message_chars]
        raw_count = value.get("@count", value.get("count", value.get("_count", 1)))
        try:
            reduce_count = max(1, int(raw_count or 1))
        except (TypeError, ValueError):
            reduce_count = 1
        return CarbonLogEntry(
            timestamp=str(value.get("@timestamp") or ""),
            message=message,
            region=str(value.get("@cid") or value.get("@idc") or ""),
            module=str(value.get("@service") or value.get("@application") or ""),
            severity=str(value.get("@severity") or ""),
            service=str(value.get("@service") or ""),
            application=str(value.get("@application") or ""),
            trace_id=str(value.get("@trace_id") or ""),
            host=str(value.get("@host") or ""),
            reduce_count=reduce_count,
            raw={key: item for key, item in value.items() if key not in {"@message", "@template"}},
        )

