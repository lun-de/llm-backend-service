"""Carbon 查询和归集使用的领域模型。"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class CarbonQuery:
    """一次有边界的 Carbon 查询；调用方必须显式提供时间范围。"""

    region: str
    module: str
    room: str = "main"
    start_time: str = ""
    end_time: str = ""
    keywords: tuple[str, ...] = ()
    include_error: bool = True
    reduce: bool = True
    limit: int = 500
    query: str | None = None


@dataclass(frozen=True, slots=True)
class CarbonLogEntry:
    """从 Carbon 返回的一条日志，保留原始字段但限制文本大小由客户端完成。"""

    timestamp: str
    message: str
    region: str
    module: str
    room: str = "main"
    severity: str = ""
    service: str = ""
    application: str = ""
    trace_id: str = ""
    host: str = ""
    reduce_count: int = 1
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def observed_count(self) -> int:
        """平台 reduce 数量；没有 reduce 字段时一条样本按 1 计。"""

        return max(1, int(self.reduce_count or 1))


@dataclass(frozen=True, slots=True)
class CarbonQueryResult:
    """Carbon 查询结果和审计元数据。"""

    total: int
    entries: tuple[CarbonLogEntry, ...]
    reduce: bool
    query: str
    fetched_at: datetime


@dataclass(slots=True)
class ReducedIssue:
    """归集后的错误问题；count 是真实 observed_count 累加值。"""

    fingerprint: str
    fingerprint_hash: str
    count: int
    region: str
    modules: set[str]
    first_seen: str
    last_seen: str
    samples: list[str] = field(default_factory=list)
    trace_ids: set[str] = field(default_factory=set)
    source_entry_count: int = 0

    @property
    def observed_count(self) -> int:
        return self.count

