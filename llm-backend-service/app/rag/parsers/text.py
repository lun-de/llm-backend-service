"""UTF-8 TXT Parser。"""

from pathlib import Path

import aiofiles

from app.core.exceptions import AppError
from app.rag.normalization import normalize_text
from app.rag.parsers.base import BaseDocumentParser
from app.rag.types import DocumentBlock, DocumentContent


class TextDocumentParser(BaseDocumentParser):
    async def parse(self, path: Path, *, filename: str) -> DocumentContent:
        try:
            async with aiofiles.open(path, "r", encoding="utf-8-sig") as source:
                text = normalize_text(await source.read())
        except UnicodeDecodeError as exc:
            raise AppError("DOCUMENT_ENCODING_INVALID", "Text documents must use UTF-8") from exc
        if not text:
            raise AppError("DOCUMENT_TEXT_EMPTY", "Document contains no extractable text")
        paragraphs = [part for part in text.split("\n\n") if part]
        blocks = [DocumentBlock(text=part, block_index=index) for index, part in enumerate(paragraphs)]
        return DocumentContent(title=Path(filename).stem, blocks=blocks)
