"""PDF Parser；CPU/同步文件操作在线程池执行，避免阻塞事件循环。"""

import asyncio
from pathlib import Path

from pypdf import PdfReader

from app.core.exceptions import AppError
from app.rag.normalization import normalize_text
from app.rag.parsers.base import BaseDocumentParser
from app.rag.types import DocumentBlock, DocumentContent


class PDFDocumentParser(BaseDocumentParser):
    async def parse(self, path: Path, *, filename: str) -> DocumentContent:
        return await asyncio.to_thread(self._parse_sync, path, filename)

    @staticmethod
    def _parse_sync(path: Path, filename: str) -> DocumentContent:
        try:
            reader = PdfReader(path)
            title = normalize_text(str((reader.metadata or {}).get("/Title") or ""))
            blocks: list[DocumentBlock] = []
            for page_number, page in enumerate(reader.pages, start=1):
                text = normalize_text(page.extract_text() or "")
                if text:
                    blocks.append(
                        DocumentBlock(text=text, block_index=len(blocks), page_number=page_number)
                    )
        except AppError:
            raise
        except Exception as exc:
            raise AppError("DOCUMENT_PARSE_FAILED", "PDF could not be parsed") from exc
        if not blocks:
            raise AppError(
                "DOCUMENT_TEXT_EMPTY",
                "PDF contains no extractable text; scanned PDF OCR is not supported",
            )
        return DocumentContent(title=title or Path(filename).stem, blocks=blocks)
