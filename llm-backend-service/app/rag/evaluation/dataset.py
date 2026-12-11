"""从受控目录加载本地 JSON 评估数据集。"""

import json
import re
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from app.core.exceptions import AppError
from app.schemas.evaluation import RAGEvaluationCase

_DATASET_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_CASE_LIST = TypeAdapter(list[RAGEvaluationCase])


class EvaluationDatasetLoader:
    def __init__(self, root: Path) -> None:
        self.root = root

    def load(self, name: str) -> list[RAGEvaluationCase]:
        """按简单名称加载数据集，拒绝路径穿越和非 JSON 内容。"""

        if not _DATASET_NAME.fullmatch(name):
            raise AppError("RAG_EVALUATION_DATASET_INVALID", "Evaluation dataset name is invalid")
        path = self.root / f"{name}.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            payload = raw["cases"] if isinstance(raw, dict) else raw
            return _CASE_LIST.validate_python(payload)
        except FileNotFoundError as error:
            raise AppError(
                "RAG_EVALUATION_DATASET_NOT_FOUND",
                "Evaluation dataset was not found",
                status_code=404,
            ) from error
        except (OSError, json.JSONDecodeError, KeyError, ValidationError, TypeError) as error:
            raise AppError(
                "RAG_EVALUATION_DATASET_INVALID",
                "Evaluation dataset is invalid",
            ) from error
