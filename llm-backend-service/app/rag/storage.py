"""不信任上传输入的本地文档存储，负责流式校验与原子落盘。"""

import codecs
import hashlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

import aiofiles
from fastapi import UploadFile

from app.core.exceptions import AppError

_TYPE_BY_SUFFIX = {".pdf": "pdf", ".md": "markdown", ".markdown": "markdown", ".txt": "txt"}
_ALLOWED_MIME = {
    "pdf": {"application/pdf", "application/octet-stream"},
    "markdown": {"text/markdown", "text/plain", "application/octet-stream"},
    "txt": {"text/plain", "application/octet-stream"},
}


@dataclass(frozen=True, slots=True)
class StoredUpload:
    filename: str
    file_type: str
    mime_type: str
    file_size: int
    file_hash: str
    storage_key: str


class DocumentStorage:
    """所有文件名均由服务生成；数据库只保存相对 storage_key。"""

    def __init__(self, root: Path, *, max_bytes: int) -> None:
        self.root = root.expanduser().resolve()
        self.max_bytes = max_bytes
        self.tmp_dir = self.root / ".tmp"
        self.trash_dir = self.root / ".trash"
        for directory in (self.root, self.tmp_dir, self.trash_dir):
            directory.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def validate_filename(filename: str | None) -> tuple[str, str, str]:
        if not filename or filename in {".", ".."} or "\x00" in filename:
            raise AppError("DOCUMENT_FILENAME_INVALID", "Invalid document filename")
        if "/" in filename or "\\" in filename or Path(filename).name != filename:
            raise AppError("DOCUMENT_FILENAME_INVALID", "Invalid document filename")
        if len(filename) > 255:
            raise AppError("DOCUMENT_FILENAME_INVALID", "Document filename is too long")
        suffix = Path(filename).suffix.lower()
        file_type = _TYPE_BY_SUFFIX.get(suffix)
        if file_type is None:
            raise AppError(
                "DOCUMENT_TYPE_UNSUPPORTED", "Only PDF, Markdown and TXT documents are supported"
            )
        return filename, suffix, file_type

    async def save_upload(self, upload: UploadFile) -> StoredUpload:
        filename, suffix, file_type = self.validate_filename(upload.filename)
        mime_type = (upload.content_type or "application/octet-stream").lower().split(";", 1)[0]
        if mime_type not in _ALLOWED_MIME[file_type]:
            raise AppError("DOCUMENT_MIME_INVALID", "Document MIME type does not match its extension")

        token = uuid.uuid4().hex
        temp_path = self.tmp_dir / f"{token}.upload"
        storage_key = f"{token[:2]}/{token}{suffix}"
        final_path = self.path_for(storage_key)
        digest = hashlib.sha256()
        size = 0
        prefix = bytearray()
        try:
            async with aiofiles.open(temp_path, "xb") as target:
                while chunk := await upload.read(64 * 1024):
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise AppError(
                            "DOCUMENT_TOO_LARGE",
                            f"Document exceeds the {self.max_bytes} byte limit",
                            status_code=413,
                        )
                    if len(prefix) < 8192:
                        prefix.extend(chunk[: 8192 - len(prefix)])
                    digest.update(chunk)
                    await target.write(chunk)
            if size == 0:
                raise AppError("DOCUMENT_EMPTY", "Uploaded document is empty")
            self._validate_content(file_type, bytes(prefix))
            final_path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(temp_path, final_path)
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise
        finally:
            await upload.close()
        return StoredUpload(filename, file_type, mime_type, size, digest.hexdigest(), storage_key)

    @staticmethod
    def _validate_content(file_type: str, prefix: bytes) -> None:
        if file_type == "pdf":
            if not prefix.startswith(b"%PDF-"):
                raise AppError("DOCUMENT_CONTENT_INVALID", "File content is not a valid PDF")
            return
        if b"\x00" in prefix:
            raise AppError("DOCUMENT_CONTENT_INVALID", "Text document contains binary data")
        try:
            # prefix 最多取前 8192 字节，末尾可能刚好截在一个多字节字符中间。
            # 增量解码器在 final=False 时允许末尾保留不完整字符，同时仍会拒绝
            # prefix 中间真正非法的 UTF-8 字节序列。
            decoder = codecs.getincrementaldecoder("utf-8-sig")()
            decoder.decode(prefix, final=False)
        except UnicodeDecodeError as exc:
            raise AppError("DOCUMENT_ENCODING_INVALID", "Text documents must use UTF-8") from exc

    def path_for(self, storage_key: str) -> Path:
        candidate = (self.root / storage_key).resolve()
        if self.root not in candidate.parents:
            raise AppError("DOCUMENT_STORAGE_KEY_INVALID", "Invalid document storage key")
        return candidate

    def delete_file(self, storage_key: str) -> None:
        self.path_for(storage_key).unlink(missing_ok=True)

    def move_to_trash(self, storage_key: str) -> Path | None:
        source = self.path_for(storage_key)
        if not source.exists():
            return None
        trash = self.trash_dir / f"{uuid.uuid4().hex}.deleted"
        os.replace(source, trash)
        return trash

    def restore_from_trash(self, trash: Path | None, storage_key: str) -> None:
        if trash is None or not trash.exists():
            return
        target = self.path_for(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(trash, target)

    @staticmethod
    def purge_trash(path: Path | None) -> None:
        if path is not None:
            path.unlink(missing_ok=True)

    def remove_empty_directories(self) -> None:
        """测试和维护辅助：仅删除存储根目录下已经为空的分片目录。"""
        for child in self.root.iterdir():
            if child.is_dir() and child not in {self.tmp_dir, self.trash_dir}:
                try:
                    child.rmdir()
                except OSError:
                    pass
