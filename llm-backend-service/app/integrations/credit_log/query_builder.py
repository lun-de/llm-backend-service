"""复用 credit-log-tool 的 Carbon 查询构造约定。"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from app.integrations.credit_log.carbon_client import CarbonLogClient
from app.integrations.credit_log.models import CarbonQuery, CarbonQueryResult

REDUCE_PIPELINE = "|reduce"


class CarbonQueryBuilder:
    """从 Skill mapping 构造带区域、AZ 和默认排除条件的查询。"""

    def __init__(self, mapping: dict[str, Any]) -> None:
        self.mapping = mapping

    @classmethod
    def from_json(cls, path: Path) -> "CarbonQueryBuilder":
        return cls(json.loads(path.read_text(encoding="utf-8")))

    @staticmethod
    def normalize_module(value: str) -> str:
        normalized = value.strip().lower().replace("_", "-")
        normalized = "-".join(normalized.split())
        if normalized.startswith("dc-"):
            normalized = normalized[3:]
        aliases = {
            "dcbackstage": "backstage",
            "notiserver": "noti-server",
            "noti-svr": "noti-server",
            "canal-adapter": "canaladapter",
            "canal-server": "canalserver",
            "canal-admin": "canaladmin",
        }
        return aliases.get(normalized, normalized)

    @staticmethod
    def quote(value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Carbon query term cannot be empty")
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    def build(self, request: CarbonQuery) -> str:
        region = request.region.strip().lower()
        module = self.normalize_module(request.module)
        room = request.room.strip().lower()
        entry = self.mapping.get("modules", {}).get(module, {}).get("regions", {}).get(region, {}).get(room)
        if not entry:
            raise ValueError(f"no Carbon mapping for module={module}, region={region}, room={room}")
        terms: list[str] = []
        keywords = list(dict.fromkeys(item.strip() for item in request.keywords if item.strip()))
        if request.include_error:
            if entry.get("error_mode") == "severity":
                terms.append('@severity = "ERROR"')
            elif "[ERROR]" not in keywords:
                keywords.insert(0, "[ERROR]")
        terms.extend(self.quote(item) for item in keywords)
        if not terms:
            raise ValueError("Carbon query must include error or keywords")
        query = " AND ".join(terms)
        for term in entry.get("default_not", []):
            query += f" not {self.quote(term)}"
        if entry.get("az"):
            query += f' AND @az = "{entry["az"]}"'
        query += f' AND @cid = "{region}"'
        if request.reduce and not re.search(r"\|\s*reduce\b", query, flags=re.I):
            query += f" {REDUCE_PIPELINE}"
        return query

    def applications(self, request: CarbonQuery) -> list[str]:
        region = request.region.strip().lower()
        module = self.normalize_module(request.module)
        room = request.room.strip().lower()
        entry = self.mapping.get("modules", {}).get(module, {}).get("regions", {}).get(region, {}).get(room)
        if not entry:
            raise ValueError(f"no Carbon mapping for module={module}, region={region}, room={room}")
        return [
            re.sub(rf"-live-{re.escape(region)}$", "", str(app).strip())
            for app in entry.get("applications", [])
            if str(app).strip()
        ]


class CarbonLogAdapter:
    """把结构化查询请求交给 Carbon 客户端。"""

    def __init__(self, client: CarbonLogClient, query_builder: CarbonQueryBuilder | None = None) -> None:
        self.client = client
        self.query_builder = query_builder

    async def search(self, request: CarbonQuery) -> CarbonQueryResult:
        query = request.query or (
            self.query_builder.build(request) if self.query_builder is not None else None
        )
        if not query:
            raise ValueError("CarbonQuery.query is required when no mapping is configured")
        applications = self.query_builder.applications(request) if self.query_builder is not None else None
        result = await self.client.search(
            query=query,
            limit=request.limit,
            reduce=request.reduce,
            applications=applications,
            start_time=request.start_time or None,
            end_time=request.end_time or None,
        )
        # Carbon 某些返回行不携带 @cid/@service；用已验证的查询范围补齐，
        # 防止后续归集把问题错误地归到空区域/空模块。
        entries = tuple(
            replace(
                entry,
                region=entry.region or request.region.strip().lower(),
                module=entry.module or request.module.strip(),
                room=request.room,
            )
            for entry in result.entries
        )
        return replace(result, entries=entries)

