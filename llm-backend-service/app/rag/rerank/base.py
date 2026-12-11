"""真实外部 Rerank 服务需要实现的统一接口。"""

from abc import ABC, abstractmethod

from app.core.exceptions import AppError
from app.rag.retrieval.types import RetrievalResult
from app.rag.rerank.types import RerankResult


class BaseReranker(ABC):
    """真实 Rerank Provider 与检索编排之间的稳定边界。

    真实实现应使用 query 对候选 Chunk 再打一次相关性分数，并按新分数输出
    至多 limit 条；检索服务不依赖具体 HTTP 协议或模型厂商。
    """

    @abstractmethod
    async def rerank(
        self, *, query: str, candidates: list[RetrievalResult], limit: int
    ) -> RerankResult:
        """按 query 重排候选；未配置真实服务的实现必须明确 applied=False。"""

    @staticmethod
    def validate_result(
        candidates: list[RetrievalResult], result: RerankResult, *, limit: int
    ) -> None:
        """拒绝外部 Provider 返回未知、重复或不可追溯的 Chunk。"""

        if limit <= 0:
            raise AppError("RERANK_LIMIT_INVALID", "Rerank limit must be greater than zero")
        if len(result.items) > limit:
            raise AppError("RERANK_RESULT_INVALID", "Reranker returned too many results")
        # 外部 Rerank 服务是不可信边界：只允许返回本次召回的 Chunk，且同一
        # Chunk 只能出现一次，避免伪造或重复来源进入最终 Context。
        allowed = {item.chunk_id for item in candidates}
        chunk_ids = [item.candidate.chunk_id for item in result.items]
        if len(chunk_ids) != len(set(chunk_ids)) or any(value not in allowed for value in chunk_ids):
            raise AppError("RERANK_RESULT_INVALID", "Reranker returned invalid candidates")
        # 重排后的名次必须从 1 连续递增，这使 Context Builder 可以稳定排序。
        ranks = [item.reranked_rank for item in result.items]
        if ranks != list(range(1, len(result.items) + 1)):
            raise AppError("RERANK_RESULT_INVALID", "Reranker returned invalid ranks")
        # original_rank 必须准确指回 pgvector 候选顺序，Provider 不能篡改历史
        # 排名。applied=True 必须有真实分数；跳过时则禁止虚构分数。
        original_ranks = {index: item.chunk_id for index, item in enumerate(candidates, start=1)}
        for item in result.items:
            if original_ranks.get(item.original_rank) != item.candidate.chunk_id:
                raise AppError("RERANK_RESULT_INVALID", "Reranker changed original ranks")
            if result.applied and item.rerank_score is None:
                raise AppError("RERANK_RESULT_INVALID", "Applied reranking requires scores")
            if not result.applied and item.rerank_score is not None:
                raise AppError("RERANK_RESULT_INVALID", "Skipped reranking cannot invent scores")
