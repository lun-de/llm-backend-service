"""保守的 Memory 冲突检测：只在有明确证据时判定。"""

from dataclasses import dataclass

from app.models.memory import Memory


@dataclass(frozen=True, slots=True)
class ConflictAssessment:
    conflicting: bool
    reason_code: str | None = None


class MemoryConflictDetector:
    """避免把“语义相似”直接等同于冲突。"""

    _VALUE_GROUPS = (
        frozenset({"今天", "昨天", "前天", "tomorrow", "today", "yesterday"}),
        frozenset({"中文", "英文", "chinese", "english"}),
        frozenset({"开启", "关闭", "启用", "禁用", "enabled", "disabled"}),
    )

    def assess(
        self,
        existing: Memory,
        *,
        new_content: str,
        new_structured_data: dict,
        explicit_correction: bool,
        similarity: float,
        conflict_threshold: float,
    ) -> ConflictAssessment:
        if similarity < conflict_threshold:
            return ConflictAssessment(False)
        if explicit_correction:
            return ConflictAssessment(True, "explicit_correction")
        shared_keys = set(existing.structured_data) & set(new_structured_data)
        if any(
            existing.structured_data[key] != new_structured_data[key]
            for key in shared_keys
        ):
            return ConflictAssessment(True, "structured_value_changed")
        old = existing.content.casefold()
        new = new_content.casefold()
        for group in self._VALUE_GROUPS:
            old_values = {value for value in group if value in old}
            new_values = {value for value in group if value in new}
            if old_values and new_values and old_values != new_values:
                return ConflictAssessment(True, "exclusive_value_changed")
        return ConflictAssessment(False)
