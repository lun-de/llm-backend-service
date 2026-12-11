from pathlib import Path

import pytest

from app.core.exceptions import AppError
from app.rag.normalization import normalize_text
from app.rag.parsers.markdown import MarkdownDocumentParser
from app.rag.parsers.pdf import PDFDocumentParser
from app.rag.parsers.text import TextDocumentParser


def test_normalize_text_preserves_paragraphs_and_cleans_controls() -> None:
    assert normalize_text("e\u0301  \r\n\r\n\r\nA\x00\t \r") == "é\n\nA"


async def test_text_and_markdown_parsers_keep_structure(tmp_path: Path) -> None:
    text_path = tmp_path / "notes.txt"
    text_path.write_text("第一段\r\n\r\n第二段", encoding="utf-8")
    text = await TextDocumentParser().parse(text_path, filename="notes.txt")
    assert [block.text for block in text.blocks] == ["第一段", "第二段"]

    markdown_path = tmp_path / "guide.md"
    markdown_path.write_text("# 总标题\n\n说明\n\n## 安装\n\n步骤", encoding="utf-8")
    markdown = await MarkdownDocumentParser().parse(markdown_path, filename="guide.md")
    assert markdown.title == "总标题"
    assert markdown.blocks[-1].section == "安装"


async def test_empty_text_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "empty.txt"
    path.write_text("\n\n", encoding="utf-8")
    with pytest.raises(AppError, match="no extractable text") as caught:
        await TextDocumentParser().parse(path, filename="empty.txt")
    assert caught.value.code == "DOCUMENT_TEXT_EMPTY"


async def test_pdf_parser_preserves_page_number(monkeypatch, tmp_path: Path) -> None:
    class Page:
        def __init__(self, value: str) -> None:
            self.value = value

        def extract_text(self) -> str:
            return self.value

    class Reader:
        metadata = {"/Title": "PDF 标题"}
        pages = [Page("第一页"), Page("  "), Page("第三页")]

    monkeypatch.setattr("app.rag.parsers.pdf.PdfReader", lambda _: Reader())
    result = await PDFDocumentParser().parse(tmp_path / "fake.pdf", filename="fake.pdf")
    assert result.title == "PDF 标题"
    assert [(block.page_number, block.text) for block in result.blocks] == [
        (1, "第一页"),
        (3, "第三页"),
    ]


async def test_broken_pdf_uses_stable_error(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        "app.rag.parsers.pdf.PdfReader", lambda _: (_ for _ in ()).throw(ValueError("secret"))
    )
    with pytest.raises(AppError) as caught:
        await PDFDocumentParser().parse(tmp_path / "bad.pdf", filename="bad.pdf")
    assert caught.value.code == "DOCUMENT_PARSE_FAILED"
    assert "secret" not in caught.value.message
