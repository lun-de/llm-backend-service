from io import BytesIO
from pathlib import Path

import pytest
from fastapi import UploadFile

from app.core.exceptions import AppError
from app.rag.storage import DocumentStorage


def upload(filename: str, content: bytes, mime: str) -> UploadFile:
    return UploadFile(filename=filename, file=BytesIO(content), headers={"content-type": mime})


async def test_storage_hashes_and_uses_generated_key(tmp_path: Path) -> None:
    storage = DocumentStorage(tmp_path, max_bytes=100)
    result = await storage.save_upload(upload("说明.txt", "你好".encode(), "text/plain"))
    assert result.filename == "说明.txt"
    assert result.file_hash == "670d9743542cae3ea7ebe36af56bd53648b0a1126162e78d81a32934a711302e"
    assert result.storage_key != result.filename
    assert storage.path_for(result.storage_key).read_text() == "你好"


@pytest.mark.parametrize("filename", ["../a.txt", "a/b.txt", "a\\b.txt", "..", "bad.exe"])
async def test_storage_rejects_unsafe_or_unsupported_names(tmp_path: Path, filename: str) -> None:
    storage = DocumentStorage(tmp_path, max_bytes=100)
    with pytest.raises(AppError):
        await storage.save_upload(upload(filename, b"hello", "text/plain"))


async def test_storage_checks_size_mime_pdf_header_and_binary_text(tmp_path: Path) -> None:
    storage = DocumentStorage(tmp_path, max_bytes=4)
    cases = [
        (upload("a.txt", b"hello", "text/plain"), "DOCUMENT_TOO_LARGE"),
        (upload("a.pdf", b"xxxx", "application/pdf"), "DOCUMENT_CONTENT_INVALID"),
        (upload("a.txt", b"a\x00b", "text/plain"), "DOCUMENT_CONTENT_INVALID"),
        (upload("a.txt", b"abc", "application/pdf"), "DOCUMENT_MIME_INVALID"),
    ]
    for item, code in cases:
        with pytest.raises(AppError) as caught:
            await storage.save_upload(item)
        assert caught.value.code == code
    assert list((tmp_path / ".tmp").iterdir()) == []


async def test_storage_accepts_utf8_when_prefix_ends_inside_multibyte_character(
    tmp_path: Path,
) -> None:
    storage = DocumentStorage(tmp_path, max_bytes=20_000)
    # 8191 个 ASCII 字节后跟三字节中文字符，8192 字节前缀会截在字符中间。
    content = b"a" * 8191 + "中".encode("utf-8") + b"tail"

    result = await storage.save_upload(upload("boundary.md", content, "text/markdown"))

    assert storage.path_for(result.storage_key).read_bytes() == content


async def test_storage_still_rejects_invalid_utf8_inside_prefix(tmp_path: Path) -> None:
    storage = DocumentStorage(tmp_path, max_bytes=100)

    with pytest.raises(AppError) as caught:
        await storage.save_upload(upload("invalid.md", b"valid\xfftext", "text/markdown"))

    assert caught.value.code == "DOCUMENT_ENCODING_INVALID"


def test_storage_key_cannot_escape_root(tmp_path: Path) -> None:
    storage = DocumentStorage(tmp_path, max_bytes=100)
    with pytest.raises(AppError) as caught:
        storage.path_for("../outside")
    assert caught.value.code == "DOCUMENT_STORAGE_KEY_INVALID"
