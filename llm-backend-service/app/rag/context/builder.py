"""按相关性、去重和 Token 预算构建可追溯 RAG Context。"""

import hashlib
import unicodedata
from typing import Any

from app.core.exceptions import AppError
from app.core.token_estimation import HeuristicTokenEstimator, TokenEstimator
from app.rag.context.types import RAGContext, RAGSource
from app.rag.retrieval.types import RetrievalResult


class RAGContextBuilder:
    """把多条最终检索结果装配成可直接放进 Prompt 的来源上下文。

    构建顺序是：按最终排名排序 → Chunk/正文双重去重 → 逐条尝试装入预算
    → 为成功装入的来源连续分配 S1、S2……。超预算来源会整条跳过，绝不截断
    成无法准确引用的半个 Chunk。
    """

    def __init__(
        self,
        estimator: TokenEstimator | None = None,
        *,
        excerpt_chars: int = 300,
    ) -> None:
        if excerpt_chars <= 0:
            raise ValueError("excerpt_chars must be greater than zero")
        self.estimator = estimator or HeuristicTokenEstimator()
        self.excerpt_chars = excerpt_chars

    def build(
        self, *, results: list[RetrievalResult], token_budget: int
    ) -> RAGContext:
        if token_budget <= 0:
            raise AppError("RAG_CONTEXT_BUDGET_INVALID", "Context token budget must be positive")

        # 第 1 步：优先使用真实/NoOp Reranker 给出的最终名次排序。
        ordered = self._ordered(results)
        # 第 2 步：同时按 chunk_id 和规范化正文去重。后者可以消除不同 Chunk
        # 中实际相同的文本，避免模型看到重复证据并浪费 Token。
        unique = self._deduplicate(ordered)
        duplicate_count = len(ordered) - len(unique)
        blocks: list[str] = []
        sources: list[RAGSource] = []

        # 第 3 步：按最终相关性顺序贪心装入。高排名结果先占预算；某条放不下
        # 就整条略过，继续尝试后面的较短结果，因此不是简单的 results[:N]。
        for result in unique:
            source_id = f"S{len(sources) + 1}"
            block = self._render_block(source_id, result)
            prospective = "\n\n".join([*blocks, block])
            if self.estimator.estimate(prospective) > token_budget:
                continue
            blocks.append(block)
            sources.append(self._source(source_id, result))

        text = "\n\n".join(blocks)
        return RAGContext(
            text=text,
            sources=sources,
            estimated_tokens=self.estimator.estimate(text) if text else 0,
            omitted_count=len(ordered) - len(sources),
            duplicate_count=duplicate_count,
        )

    @staticmethod
    def _ordered(results: list[RetrievalResult]) -> list[RetrievalResult]:
        """按重排名次、相关性分数和原输入位置生成稳定顺序。"""

        indexed = list(enumerate(results))
        return [
            item
            for _, item in sorted(
                indexed,
                key=lambda pair: (
                    # 有效 reranked_rank 最优先；0 表示尚未赋值，排到最后。
                    pair[1].reranked_rank if pair[1].reranked_rank > 0 else 10**9,
                    # 排名相同时，真实 rerank_score 优先；未重排则回退到
                    # pgvector retrieval_score。负号表示高分排在前面。
                    -(
                        pair[1].rerank_score
                        if pair[1].rerank_score is not None
                        else pair[1].retrieval_score
                    ),
                    pair[0],
                ),
            )
        ]

    @staticmethod
    def _content_key(content: str) -> str:
        """生成忽略 Unicode 形式、大小写和空白差异的正文指纹。"""

        normalized = " ".join(unicodedata.normalize("NFC", content).casefold().split())
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def _deduplicate(self, results: list[RetrievalResult]) -> list[RetrievalResult]:
        seen_chunks = set()
        seen_content = set()
        unique = []
        for result in results:
            content_key = self._content_key(result.content)
            if result.chunk_id in seen_chunks or content_key in seen_content:
                continue
            seen_chunks.add(result.chunk_id)
            seen_content.add(content_key)
            unique.append(result)
        return unique

    @staticmethod
    def _metadata_value(metadata: dict[str, Any], singular: str, plural: str) -> Any:
        value = metadata.get(singular)
        if value is not None:
            return value
        values = metadata.get(plural)
        if isinstance(values, list) and values:
            return values[0]
        return None

    def _render_block(self, source_id: str, result: RetrievalResult) -> str:
        """渲染给模型看的完整来源块，来源标签与正文始终绑定。"""

        page = self._metadata_value(result.metadata, "page_number", "page_numbers")
        section = self._metadata_value(result.metadata, "section", "sections")
        location = [f"filename={result.filename}", f"chunk_index={result.chunk_index}"]
        if isinstance(page, int):
            location.append(f"page_number={page}")
        if isinstance(section, str) and section:
            location.append(f"section={section}")
        return f"[{source_id}] {'; '.join(location)}\n{result.content.strip()}"

    def _source(self, source_id: str, result: RetrievalResult) -> RAGSource:
        """生成返回客户端的可信来源对象，不采用模型自行声称的来源。"""

        page = self._metadata_value(result.metadata, "page_number", "page_numbers")
        section = self._metadata_value(result.metadata, "section", "sections")
        excerpt = " ".join(result.content.split())[: self.excerpt_chars]
        return RAGSource(
            source_id=source_id,
            document_id=result.document_id,
            filename=result.filename,
            file_type=result.file_type,
            chunk_id=result.chunk_id,
            chunk_index=result.chunk_index,
            page_number=page if isinstance(page, int) else None,
            section=section if isinstance(section, str) else None,
            content_excerpt=excerpt,
            retrieval_score=result.retrieval_score,
            rerank_score=result.rerank_score,
            original_rank=result.original_rank,
            reranked_rank=result.reranked_rank,
        )
