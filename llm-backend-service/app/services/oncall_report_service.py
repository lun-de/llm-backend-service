"""值班日报生成。

日报同时汇总未完成事件和已完成事件，便于值班交接时看到当前积压与当天
已经解决/关闭的工作量。事件明细统一展示服务、区域、严重级别和负责人。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.integrations.mcp.error_collection_client import ErrorCollectionMcpClient


class OncallReportService:
    def __init__(self, client: ErrorCollectionMcpClient, *, max_events: int = 200) -> None:
        self.client = client
        self.max_events = max_events

    async def build_daily_report(self, *, report_as_of: datetime | None = None) -> str:
        as_of = report_as_of or datetime.now(UTC)
        query_options: dict[str, Any] = {"page": 1, "pageSize": self.max_events}
        if report_as_of is not None:
            # 只有调用方明确指定快照时间时才传 reportAsOf。定时日报默认
            # 查询当前数据，避免不同数据库时区配置把当天事件误过滤掉。
            query_options["reportAsOf"] = as_of.isoformat()
        unresolved_result = await self.client.event_search_unresolved(
            statuses=["OPEN", "IN_PROGRESS", "REOPENED"], **query_options
        )
        unresolved = await self._hydrate(self._items(unresolved_result)[: self.max_events])

        # 兼容尚未升级错误收集 MCP 的旧环境：已完成查询不可用时，日报仍然
        # 保留未完成部分，并明确写出已完成部分暂不可用。
        completed_unavailable = False
        completed: list[dict[str, Any]] = []
        search_completed = getattr(self.client, "event_search_completed", None)
        if search_completed is not None:
            try:
                completed_result = await search_completed(
                    statuses=["RESOLVED", "CLOSED"], **query_options
                )
                completed = await self._hydrate(self._items(completed_result)[: self.max_events])
            except Exception:
                completed_unavailable = True

        return self._render(unresolved, completed, as_of, completed_unavailable=completed_unavailable)

    async def _hydrate(self, items: list[Any]) -> list[dict[str, Any]]:
        details: list[dict[str, Any]] = []
        for item in items:
            if isinstance(item, dict) and item.get("eventId"):
                try:
                    detail = await self.client.event_get(str(item["eventId"]))
                    # event_get 返回事件状态/历史，列表查询返回服务、区域、级别；
                    # 合并两者，避免详情响应覆盖掉日报所需的上下文字段。
                    details.append({**item, **detail} if isinstance(detail, dict) else item)
                except Exception:
                    # 单个事件详情失败不应阻断整份日报；保留列表摘要并标注缺口。
                    details.append({**item, "detailUnavailable": True})
            elif isinstance(item, dict):
                details.append(item)
        return details

    @staticmethod
    def _items(value: Any) -> list[Any]:
        if isinstance(value, dict):
            for key in ("items", "events", "content"):
                if isinstance(value.get(key), list):
                    return value[key]
        return value if isinstance(value, list) else []

    @staticmethod
    def _render(
        unresolved: list[dict[str, Any]],
        completed: list[dict[str, Any]],
        as_of: datetime,
        *,
        completed_unavailable: bool = False,
    ) -> str:
        lines = [
            f"# 值班日报（{as_of.strftime('%Y-%m-%d %H:%M %Z')}）",
            "",
            f"未完成事件数：{len(unresolved)}",
            f"已完成事件数：{len(completed)}",
            "",
        ]
        # 保留旧日报中的关键字段，避免现有订阅方只识别这行摘要。
        lines.append(f"未关闭事件数：{len(unresolved)}")
        if completed_unavailable:
            lines.append("已完成事件：查询暂不可用（请确认错误收集系统已升级并注册 event_search_completed）。")
        lines.append("")
        lines.append("## 未完成事件")
        if not unresolved:
            lines.append("当前没有 OPEN、IN_PROGRESS 或 REOPENED 事件。")
        else:
            OncallReportService._append_table(lines, unresolved)
        lines.extend(["", "## 已完成事件"])
        if not completed and not completed_unavailable:
            lines.append("当前没有 RESOLVED 或 CLOSED 事件。")
        elif completed:
            OncallReportService._append_table(lines, completed)
        return "\n".join(lines) + "\n"

    @staticmethod
    def _append_table(lines: list[str], items: list[dict[str, Any]]) -> None:
        lines.extend(["| eventId | 状态 | 服务 | 区域 | 严重级别 | 负责人 | 版本 |", "|---|---|---|---|---|---|---|"])
        for item in items:
            lines.append(
                "| {event} | {status} | {service} | {region} | {severity} | {assignee} | {version} |".format(
                    event=item.get("eventId", item.get("id", "unknown")),
                    status=item.get("status", "unknown"),
                    service=item.get("serviceName", item.get("service", "-")),
                    region=item.get("region", "-"),
                    severity=item.get("severity", "-"),
                    assignee=item.get("assignee", "-"),
                    version=item.get("version", item.get("expectedVersion", "-")),
                )
            )
            if item.get("detailUnavailable"):
                lines.append("  - 备注：事件详情拉取失败，以上为列表摘要。")

