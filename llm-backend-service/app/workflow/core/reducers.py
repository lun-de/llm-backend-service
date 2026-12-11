"""并行 Workflow State 的确定性 Reducer。"""

from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any


class WorkflowStateConflict(ValueError):
    """两个并行分支尝试为同一逻辑键写入不同结果。"""


def append_unique_strings(
    current: Sequence[str] | None, update: Sequence[str] | None
) -> list[str]:
    """稳定追加并去重；结果不依赖重复更新次数。"""

    result: list[str] = []
    seen: set[str] = set()
    for value in (*tuple(current or ()), *tuple(update or ())):
        normalized = value.strip()
        if normalized and normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return result


def _merge_unique_mapping(
    current: Mapping[str, Any] | None,
    update: Mapping[str, Any] | None,
    *,
    label: str,
) -> dict[str, Any]:
    """合并稳定键；同键相同值可重放，不同值明确报冲突。"""

    result = deepcopy(dict(current or {}))
    for key, value in (update or {}).items():
        normalized_key = key.strip()
        if not normalized_key:
            raise WorkflowStateConflict(f"{label} key cannot be blank")
        if normalized_key in result and result[normalized_key] != value:
            raise WorkflowStateConflict(
                f"Conflicting {label} update for key: {normalized_key}"
            )
        result[normalized_key] = deepcopy(value)
    return result


def merge_node_results(
    current: Mapping[str, Any] | None, update: Mapping[str, Any] | None
) -> dict[str, Any]:
    """按 Node 名称合并结果，支持 Checkpoint 重放但拒绝静默覆盖。"""

    return _merge_unique_mapping(current, update, label="node result")


def merge_branch_results(
    current: Mapping[str, Any] | None, update: Mapping[str, Any] | None
) -> dict[str, Any]:
    """按稳定 branch key 聚合 Fan-out 结果。"""

    return _merge_unique_mapping(current, update, label="branch result")
