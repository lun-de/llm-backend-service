"""日志归一化、指纹和语义归集。

Carbon 的 ``|reduce`` 返回的是聚合行，不是“一行一错误”。因此这里始终使用
``reduce_count`` 作为计数增量，绝不把返回行数误当成错误数。
"""

from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from collections.abc import Iterable

from app.integrations.credit_log.models import CarbonLogEntry, ReducedIssue


def normalize_message(message: str) -> str:
    """移除时间、ID、编码串等高基数变量，保留可解释的错误语义。"""

    value = message[:10_000]
    value = re.sub(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?", "<time>", value)
    value = re.sub(r"\d{8}_\d{10,}(?:_\d+)+", "<business-id>", value)
    value = re.sub(r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b", "<uuid>", value, flags=re.I)
    value = re.sub(r"[A-Za-z0-9+/]{40,}={0,2}", "<encoded>", value)
    value = re.sub(r"\b[0-9a-f]{16,}\b", "<hex>", value, flags=re.I)
    value = re.sub(r"\b(case|user|loan|order|task|batch)Id\s*(?:is|=|:)?\s*\d+\b", r"\1Id=<id>", value, flags=re.I)
    value = re.sub(r"\b\d{10,}\b", "<num>", value)
    value = re.sub(r"\b\d+(?:\.\d+)?\s*(?:ms|s|us|µs)\b", "<duration>", value, flags=re.I)
    return re.sub(r"\s+", " ", value).strip()


def _error_code(message: str) -> str:
    match = re.search(r"\berrorCode[:=]\s*(-?\d+)", message, flags=re.I)
    return f"errorCode:{match.group(1)}" if match else ""


def _file_line(message: str) -> str:
    match = re.search(r"([A-Za-z0-9_./-]+\.go:\d+)", message)
    return match.group(1) if match else ""


def fingerprint_for(entry: CarbonLogEntry) -> str:
    """生成稳定的人类可读指纹；哈希由 ``fingerprint_hash`` 生成。"""

    parts = [entry.module]
    if file_line := _file_line(entry.message):
        parts.append(file_line)
    if code := _error_code(entry.message):
        parts.append(code)
    parts.append(normalize_message(entry.message)[:260])
    return " | ".join(parts)


def fingerprint_hash(fingerprint: str) -> str:
    """使用完整 SHA-256 十六进制值，避免短哈希碰撞。"""

    return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()


def reduce_entries(entries: Iterable[CarbonLogEntry]) -> list[ReducedIssue]:
    """按指纹合并日志，并准确累加每条 Carbon reduce 的 observed_count。"""

    groups: OrderedDict[str, ReducedIssue] = OrderedDict()
    for entry in entries:
        fingerprint = fingerprint_for(entry)
        issue = groups.get(fingerprint)
        if issue is None:
            issue = ReducedIssue(
                fingerprint=fingerprint,
                fingerprint_hash=fingerprint_hash(fingerprint),
                count=0,
                region=entry.region,
                modules=set(),
                first_seen=entry.timestamp,
                last_seen=entry.timestamp,
            )
            groups[fingerprint] = issue
        issue.count += entry.observed_count
        issue.source_entry_count += 1
        issue.modules.add(entry.module)
        if entry.timestamp:
            if not issue.first_seen or entry.timestamp < issue.first_seen:
                issue.first_seen = entry.timestamp
            if not issue.last_seen or entry.timestamp > issue.last_seen:
                issue.last_seen = entry.timestamp
        normalized = normalize_message(entry.message)
        if normalized not in issue.samples and len(issue.samples) < 5:
            issue.samples.append(normalized)
        if entry.trace_id:
            issue.trace_ids.add(entry.trace_id)
    return sorted(groups.values(), key=lambda item: (-item.count, item.fingerprint))

