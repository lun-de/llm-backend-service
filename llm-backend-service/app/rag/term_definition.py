"""从知识库上下文中确定性提取术语定义。"""

from dataclasses import dataclass
import re


@dataclass(frozen=True, slots=True)
class TermDefinition:
    """术语表中的一条可信定义。"""

    term: str
    standard: str
    description: str
    answer: str


_QUERY_PATTERNS = (
    re.compile(r"^\s*(?:请问|请解释|请介绍)?\s*(?P<term>[\w][\w ._/-]{0,80}?)\s*(?:是)?什么(?:意思)?\s*[？?。！!]*\s*$", re.I),
    re.compile(r"^\s*什么是\s*(?P<term>[\w][\w ._/-]{0,80}?)\s*[？?。！!]*\s*$", re.I),
    re.compile(r"^\s*(?P<term>[\w][\w ._/-]{0,80}?)\s*(?:代表什么|属于什么|的含义是什么|指什么)\s*[？?。！!]*\s*$", re.I),
)


def extract_term_from_query(query: str) -> str | None:
    """识别术语定义类问题中的目标词。"""

    normalized = " ".join(query.strip().split())
    for pattern in _QUERY_PATTERNS:
        match = pattern.match(normalized)
        if match:
            term = match.group("term").strip(" `。！？?!")
            return term or None
    # Agent 可能已经把“BCL 是什么”压缩成 knowledge_search(query="BCL")。
    # 只有短、无句式的术语候选才走这个兜底，避免普通自然语言被误判成术语。
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9._/-]{0,80}", normalized):
        return normalized
    return None


def _answer(term: str, standard: str, description: str) -> str:
    if "产品" in description:
        return f"{term} 是 {standard}，属于催收业务的一个产品口径。"
    if description:
        return f"{term} 是 {standard}。{description}"
    return f"{term} 是 {standard}。"


def extract_term_definition(query: str, context: str) -> TermDefinition | None:
    """从 Markdown 表格或简单键值行中提取目标术语的精确行。"""

    term = extract_term_from_query(query)
    if not term:
        return None
    folded_term = term.casefold()
    for raw_line in context.splitlines():
        line = raw_line.strip()
        if not (line.startswith("|") and line.endswith("|")):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) < 3 or cells[0].casefold() != folded_term:
            continue
        standard, description = cells[1], cells[2]
        if not standard or not description or set(standard) <= {"-"}:
            continue
        return TermDefinition(term, standard, description, _answer(term, standard, description))

    pattern = re.compile(
        rf"^\s*(?:[-*]\s*)?{re.escape(term)}\s*[:：-]\s*(?P<value>.+?)\s*$", re.I
    )
    for raw_line in context.splitlines():
        match = pattern.match(raw_line)
        if match:
            value = match.group("value").strip()
            if value:
                return TermDefinition(term, value, "", _answer(term, value, ""))
    return None
