"""确定性结果聚合、重复检测和字段冲突识别。"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from app.multi_agent.core import ReviewDecision


@dataclass(frozen=True, slots=True)
class DetectedConflict:
    conflict_type: str
    field_path: str
    candidates: list[dict[str, Any]]


@dataclass(frozen=True, slots=True)
class AggregationResult:
    result: dict[str, Any]
    conflicts: tuple[DetectedConflict, ...]
    duplicate_task_ids: tuple[str, ...]


class ResultAggregator:
    """只执行确定性归并，不让 LLM 通过最后写入覆盖冲突。"""

    def aggregate(self, task_results: list[dict[str, Any]]) -> AggregationResult:
        successful = [item for item in task_results if item.get("status") == "completed"]
        failed = [item for item in task_results if item.get("status") != "completed"]
        hashes: dict[str, str] = {}
        duplicate_ids: list[str] = []
        field_values: dict[str, list[dict[str, Any]]] = {}
        for item in successful:
            payload = item.get("output") or {}
            digest = hashlib.sha256(
                json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
            ).hexdigest()
            if digest in hashes:
                duplicate_ids.append(str(item["task_id"]))
            else:
                hashes[digest] = str(item["task_id"])
            for field, value in (payload.get("structured_data") or {}).items():
                field_values.setdefault(field, []).append(
                    {"task_id": str(item["task_id"]), "value": value}
                )
        conflicts: list[DetectedConflict] = []
        for field, candidates in field_values.items():
            canonical = {
                json.dumps(candidate["value"], ensure_ascii=False, sort_keys=True)
                for candidate in candidates
            }
            if len(canonical) > 1:
                conflicts.append(
                    DetectedConflict("field_mismatch", field, candidates)
                )
        return AggregationResult(
            result={
                "status": "partial" if failed else "completed",
                "successful_count": len(successful),
                "failed_count": len(failed),
                "tasks": task_results,
                "unresolved_conflict_count": len(conflicts),
                "conflicts": [
                    {
                        "type": item.conflict_type,
                        "field_path": item.field_path,
                        "candidates": item.candidates,
                    }
                    for item in conflicts
                ],
            },
            conflicts=tuple(conflicts),
            duplicate_task_ids=tuple(duplicate_ids),
        )


class ResultReviewer:
    """V1 确定性审查门禁；复杂冲突明确转人工，不伪造自动结论。"""

    def review(self, aggregation: AggregationResult) -> ReviewDecision:
        if aggregation.conflicts:
            return ReviewDecision(
                decision="human_required",
                confidence=0.5,
                reasons=["存在无法通过确定性规则自动解决的结果冲突"],
            )
        if aggregation.result["failed_count"]:
            return ReviewDecision(
                decision="revise",
                confidence=0.6,
                reasons=["存在失败或超时的必要子任务"],
            )
        return ReviewDecision(
            decision="pass", confidence=0.95, reasons=["结构化任务全部完成且无冲突"]
        )
