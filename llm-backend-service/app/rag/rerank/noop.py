"""未配置真实 Rerank 服务时使用的诚实跳过实现。"""

from app.core.exceptions import AppError
from app.rag.retrieval.types import RetrievalResult
from app.rag.rerank.base import BaseReranker
from app.rag.rerank.types import RerankItem, RerankResult


class NoOpReranker(BaseReranker):
    """默认 Reranker：不改变顺序，只执行最终 Top-K 截断。

    这是当前实际运行的实现。它明确返回 ``applied=False/provider=none``，
    表示没有调用真实重排模型，而不是用向量分数伪造成 Rerank 分数。
    """

    async def rerank(
        self, *, query: str, candidates: list[RetrievalResult], limit: int
    ) -> RerankResult:
        if not query.strip():
            raise AppError("RERANK_QUERY_INVALID", "Rerank query cannot be blank")
        if limit <= 0:
            raise AppError("RERANK_LIMIT_INVALID", "Rerank limit must be greater than zero")
        # candidates 已按 pgvector 相似度从高到低排列。切片完成最终 top_k，
        # original_rank 与 reranked_rank 相同，rerank_score 保持 None。
        items = [
            RerankItem(
                candidate=candidate,
                original_rank=original_rank,
                reranked_rank=original_rank,
                rerank_score=None,
            )
            for original_rank, candidate in enumerate(candidates[:limit], start=1)
        ]
        result = RerankResult(items=items, applied=False, provider="none")
        self.validate_result(candidates, result, limit=limit)
        return result
