"""文档 Parser 接口。"""

from abc import ABC, abstractmethod
from pathlib import Path

from app.rag.types import DocumentContent


class BaseDocumentParser(ABC):
    @abstractmethod
    async def parse(self, path: Path, *, filename: str) -> DocumentContent:
        """解析文件并返回与文件格式无关的内容。"""
