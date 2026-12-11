"""按受信任的 file_type 选择 Parser。"""

from app.core.exceptions import AppError
from app.rag.parsers.base import BaseDocumentParser
from app.rag.parsers.markdown import MarkdownDocumentParser
from app.rag.parsers.pdf import PDFDocumentParser
from app.rag.parsers.text import TextDocumentParser


class DocumentParserFactory:
    def __init__(self) -> None:
        self._parsers: dict[str, BaseDocumentParser] = {
            "pdf": PDFDocumentParser(),
            "markdown": MarkdownDocumentParser(),
            "txt": TextDocumentParser(),
        }

    def get(self, file_type: str) -> BaseDocumentParser:
        try:
            return self._parsers[file_type]
        except KeyError as exc:
            raise AppError("DOCUMENT_TYPE_UNSUPPORTED", "Unsupported document type") from exc
