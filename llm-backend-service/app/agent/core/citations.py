"""从真实知识检索工具结果补全最终答案的来源引用。"""

import re
from collections.abc import Iterable

from app.agent.core.state import AgentToolResult
from app.rag.term_definition import extract_term_definition

_SOURCE_ID = re.compile(r"^S[1-9]\d*$")
_MAX_SOURCES = 20
_MAX_FILENAME_CHARS = 200


def attach_tool_citations(
    answer: str,
    tool_results: Iterable[AgentToolResult],
) -> str:
    """只根据成功的 knowledge_search Observation 追加模型遗漏的引用。"""

    sources: list[tuple[str, str]] = []
    seen: set[str] = set()
    for result in tool_results:
        if not result.success or result.tool_name != "knowledge_search":
            continue
        if not isinstance(result.data, dict):
            continue
        raw_sources = result.data.get("sources")
        if not isinstance(raw_sources, list):
            continue
        for item in raw_sources:
            if not isinstance(item, dict):
                continue
            source_id = item.get("source_id")
            if not isinstance(source_id, str) or not _SOURCE_ID.fullmatch(source_id):
                continue
            if source_id in seen:
                continue
            filename = item.get("filename")
            label = (
                " ".join(filename.split())[:_MAX_FILENAME_CHARS]
                if isinstance(filename, str) and filename.strip()
                else "知识库来源"
            )
            sources.append((source_id, label))
            seen.add(source_id)
            if len(sources) >= _MAX_SOURCES:
                break
        if len(sources) >= _MAX_SOURCES:
            break

    missing = [item for item in sources if f"[{item[0]}]" not in answer]
    if not missing:
        return answer
    references = "\n".join(f"- [{source_id}] {label}" for source_id, label in missing)
    return f"{answer.rstrip()}\n\n参考来源：\n{references}"


def prefer_direct_definition_answer(
    answer: str,
    tool_results: Iterable[AgentToolResult],
) -> str:
    """术语定义命中时，优先返回可信检索行对应的短答案。"""

    for result in tool_results:
        if not result.success or result.tool_name != "knowledge_search":
            continue
        if not isinstance(result.data, dict):
            continue
        hint = result.data.get("direct_answer_hint")
        if isinstance(hint, dict) and isinstance(hint.get("answer"), str):
            return hint["answer"].strip()
        query = result.data.get("query")
        context = result.data.get("context")
        if isinstance(query, str) and isinstance(context, str):
            definition = extract_term_definition(query, context)
            if definition:
                return definition.answer
    return answer
