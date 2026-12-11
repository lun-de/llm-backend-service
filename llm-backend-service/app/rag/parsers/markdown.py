"""轻量 Markdown Parser，保留最近标题作为章节元数据。"""

import re
from pathlib import Path

import aiofiles

from app.core.exceptions import AppError
from app.rag.normalization import normalize_text
from app.rag.parsers.base import BaseDocumentParser
from app.rag.types import DocumentBlock, DocumentContent

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


class MarkdownDocumentParser(BaseDocumentParser):
    async def parse(self, path: Path, *, filename: str) -> DocumentContent:
        try:
            async with aiofiles.open(path, "r", encoding="utf-8-sig") as source:
                text = normalize_text(await source.read())
        except UnicodeDecodeError as exc:
            raise AppError("DOCUMENT_ENCODING_INVALID", "Markdown must use UTF-8") from exc
        if not text:
            raise AppError("DOCUMENT_TEXT_EMPTY", "Document contains no extractable text")
        blocks: list[DocumentBlock] = []
        section: str | None = None
        title = Path(filename).stem
        for part in text.split("\n\n"):
            match = _HEADING.match(part.split("\n", 1)[0])
            if match:
                section = match.group(2).strip()
                if match.group(1) == "#" and title == Path(filename).stem:
                    title = section
            blocks.append(DocumentBlock(text=part, block_index=len(blocks), section=section))
        return DocumentContent(title=title, blocks=blocks)
