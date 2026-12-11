#!/usr/bin/env python3
"""用临时知识库运行 Phase 9.8 真实 API 评估，并在结束后自动清理。"""

import argparse
import json
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS = PROJECT_ROOT / "tests" / "fixtures" / "rag_corpus"
DEFAULT_DATASET = PROJECT_ROOT / "tests" / "fixtures" / "rag_evaluation.json"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run repeatable local RAG evaluation")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--user-id", default="phase-9.8-evaluation")
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--similarity-threshold", type=float, default=0.1)
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def require_data(response: httpx.Response) -> dict:
    response.raise_for_status()
    payload = response.json()
    if "data" not in payload:
        raise RuntimeError(f"API response does not contain data: {payload}")
    return payload["data"]


def main() -> int:
    args = parse_args()
    headers = {"X-User-ID": args.user_id}
    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    knowledge_base_id: str | None = None
    with httpx.Client(base_url=args.base_url, headers=headers, timeout=180) as client:
        try:
            created = require_data(
                client.post(
                    "/api/v1/knowledge-bases",
                    json={
                        "name": "Phase 9.8 临时评估知识库",
                        "description": "由评估脚本创建，结束后自动删除",
                    },
                )
            )
            knowledge_base_id = created["id"]
            for path in sorted(args.corpus.iterdir()):
                if path.suffix.lower() not in {".md", ".markdown", ".txt", ".pdf"}:
                    continue
                with path.open("rb") as file_handle:
                    require_data(
                        client.post(
                            f"/api/v1/knowledge-bases/{knowledge_base_id}/documents",
                            files={"file": (path.name, file_handle)},
                        )
                    )
            report = require_data(
                client.post(
                    "/api/v1/rag/evaluation",
                    json={
                        "knowledge_base_id": knowledge_base_id,
                        "cases": dataset["cases"],
                        "top_k": args.top_k,
                        "similarity_threshold": args.similarity_threshold,
                        "temperature": 0,
                    },
                )
            )
            rendered = json.dumps(report, ensure_ascii=False, indent=2)
            if args.output is not None:
                args.output.write_text(rendered + "\n", encoding="utf-8")
            print(rendered)
            return 0
        finally:
            if knowledge_base_id is not None:
                try:
                    response = client.delete(f"/api/v1/knowledge-bases/{knowledge_base_id}")
                    if response.is_error:
                        print(f"warning: temporary knowledge base cleanup failed: {response.text}")
                except httpx.HTTPError as error:
                    # 清理失败不能覆盖真正的评估异常；保留知识库 ID 便于人工补偿。
                    print(
                        "warning: temporary knowledge base cleanup request failed "
                        f"for {knowledge_base_id}: {error}"
                    )


if __name__ == "__main__":
    raise SystemExit(main())
