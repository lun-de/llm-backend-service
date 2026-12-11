from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.monitoring import MetricsRegistry
from app.embedding.base import BaseEmbeddingProvider
from app.embedding.service import EmbeddingService
from app.embedding.types import EmbeddingResponse
from app.rag.retrieval.service import RetrievalService
from app.rag.rerank.base import BaseReranker
from app.rag.rerank.types import RerankItem, RerankResult
from app.rag.vector_store.base import (
    BaseVectorStore,
    VectorSearchFilter,
    VectorSearchResult,
)
from app.rag.vector_store.pgvector import PgVectorStore


class QueryProvider(BaseEmbeddingProvider):
    def __init__(self) -> None:
        self.inputs = []

    async def embed(self, text: str) -> EmbeddingResponse:
        return await self.embed_batch([text])

    async def embed_batch(self, texts: list[str]) -> EmbeddingResponse:
        self.inputs.extend(texts)
        return EmbeddingResponse([[0.5] * 512 for _ in texts], "qwen3-embedding:0.6b", 512)


class FakeKnowledgeBases:
    def __init__(self, item) -> None:
        self.item = item
        self.calls = []

    async def get_for_owner(self, knowledge_base_id, owner_id, tenant_id="dev-tenant"):
        self.calls.append((knowledge_base_id, owner_id, tenant_id))
        return self.item


class FakeVectorStore(BaseVectorStore):
    def __init__(self, results: list[VectorSearchResult]) -> None:
        self.results = results
        self.calls = []

    async def search(self, **kwargs) -> list[VectorSearchResult]:
        self.calls.append(kwargs)
        return self.results


class ReverseScoreReranker(BaseReranker):
    async def rerank(self, *, query, candidates, limit) -> RerankResult:
        original_ranks = {item.chunk_id: index for index, item in enumerate(candidates, start=1)}
        ordered = list(reversed(candidates))[:limit]
        return RerankResult(
            items=[
                RerankItem(
                    candidate=item,
                    original_rank=original_ranks[item.chunk_id],
                    reranked_rank=index,
                    rerank_score=1.0 - index / 10,
                )
                for index, item in enumerate(ordered, start=1)
            ],
            applied=True,
            provider="test",
            model="deterministic-reranker",
        )


def candidate(similarity: float, *, document_id=None, chunk_index=0) -> VectorSearchResult:
    document_id = document_id or uuid4()
    return VectorSearchResult(
        chunk_id=uuid4(),
        document_id=document_id,
        knowledge_base_id=uuid4(),
        filename="manual.md",
        file_type="markdown",
        chunk_index=chunk_index,
        content=f"content-{chunk_index}",
        token_count=10,
        metadata={"section": "安装"},
        distance=1 - similarity,
        similarity=similarity,
    )


def knowledge_base_profile(**overrides):
    values = {
        "embedding_provider": "local_qwen",
        "embedding_model": "qwen3-embedding:0.6b",
        "embedding_dimension": 512,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


async def test_retrieval_applies_threshold_top_k_filters_and_metrics() -> None:
    kb_id = uuid4()
    document_id = uuid4()
    provider = QueryProvider()
    vectors = FakeVectorStore(
        [candidate(0.91, chunk_index=0), candidate(0.61, chunk_index=1), candidate(0.2, chunk_index=2)]
    )
    metrics = MetricsRegistry()
    service = RetrievalService(
        FakeKnowledgeBases(knowledge_base_profile()),
        EmbeddingService(provider, batch_size=32, dimension=512),
        vectors,
        Settings(app_env="test", rag_retrieval_oversample_factor=3, _env_file=None),
        metrics,
    )
    filters = VectorSearchFilter(
        document_ids=(document_id,), file_type="markdown", page_number=2, section="安装"
    )
    result = await service.search(
        owner_id="user-a",
        knowledge_base_id=kb_id,
        query="如何安装？",
        top_k=2,
        similarity_threshold=0.5,
        filters=filters,
    )
    assert provider.inputs == ["如何安装？"]
    assert [item.retrieval_score for item in result.results] == [0.91, 0.61]
    assert vectors.calls[0]["limit"] == 6
    assert vectors.calls[0]["query_vector"] == [0.5] * 512
    assert vectors.calls[0]["filters"] == filters
    assert result.rerank_applied is False
    assert result.rerank_status == "skipped"
    assert result.rerank_provider == "none"
    assert [item.original_rank for item in result.results] == [1, 2]
    assert [item.reranked_rank for item in result.results] == [1, 2]
    assert all(item.rerank_score is None for item in result.results)
    rendered = metrics.render()
    assert "llm_backend_rag_retrieval_total 1" in rendered
    assert "llm_backend_rag_retrieval_empty_total 0" in rendered


async def test_retrieval_empty_result_is_success_and_counted() -> None:
    metrics = MetricsRegistry()
    service = RetrievalService(
        FakeKnowledgeBases(knowledge_base_profile()),
        EmbeddingService(QueryProvider(), batch_size=32, dimension=512),
        FakeVectorStore([]),
        Settings(app_env="test", _env_file=None),
        metrics,
    )
    result = await service.search(
        owner_id="user-a",
        knowledge_base_id=uuid4(),
        query="不存在",
        top_k=5,
        similarity_threshold=0.9,
        filters=VectorSearchFilter(),
    )
    assert result.results == []
    assert "llm_backend_rag_retrieval_empty_total 1" in metrics.render()


async def test_retrieval_hides_other_users_knowledge_base() -> None:
    provider = QueryProvider()
    service = RetrievalService(
        FakeKnowledgeBases(None),
        EmbeddingService(provider, batch_size=32, dimension=512),
        FakeVectorStore([]),
        Settings(app_env="test", _env_file=None),
    )
    with pytest.raises(AppError) as hidden:
        await service.search(
            owner_id="other-user",
            knowledge_base_id=uuid4(),
            query="secret",
            top_k=5,
            similarity_threshold=0.25,
            filters=VectorSearchFilter(),
        )
    assert hidden.value.status_code == 404
    assert provider.inputs == []


async def test_retrieval_passes_thresholded_candidates_to_real_reranker() -> None:
    vectors = FakeVectorStore(
        [candidate(0.9, chunk_index=0), candidate(0.8, chunk_index=1), candidate(0.1, chunk_index=2)]
    )
    service = RetrievalService(
        FakeKnowledgeBases(knowledge_base_profile()),
        EmbeddingService(QueryProvider(), batch_size=32, dimension=512),
        vectors,
        Settings(app_env="test", _env_file=None),
        reranker=ReverseScoreReranker(),
    )

    result = await service.search(
        owner_id="user-a",
        knowledge_base_id=uuid4(),
        query="重新排序",
        top_k=2,
        similarity_threshold=0.5,
        filters=VectorSearchFilter(),
    )

    assert [item.chunk_index for item in result.results] == [1, 0]
    assert [item.original_rank for item in result.results] == [2, 1]
    assert [item.reranked_rank for item in result.results] == [1, 2]
    assert [item.rerank_score for item in result.results] == [0.9, 0.8]
    assert result.rerank_applied is True
    assert result.rerank_status == "applied"
    assert result.rerank_provider == "test"
    assert result.rerank_model == "deterministic-reranker"


async def test_retrieval_rejects_incompatible_embedding_profile_before_embedding() -> None:
    provider = QueryProvider()
    service = RetrievalService(
        FakeKnowledgeBases(knowledge_base_profile(embedding_model="another-model")),
        EmbeddingService(provider, batch_size=32, dimension=512),
        FakeVectorStore([]),
        Settings(app_env="test", _env_file=None),
    )
    with pytest.raises(AppError) as mismatch:
        await service.search(
            owner_id="user-a",
            knowledge_base_id=uuid4(),
            query="test",
            top_k=5,
            similarity_threshold=0.25,
            filters=VectorSearchFilter(),
        )
    assert mismatch.value.code == "EMBEDDING_PROFILE_MISMATCH"
    assert mismatch.value.status_code == 409
    assert provider.inputs == []


def test_pgvector_statement_uses_native_cosine_and_whitelisted_filters() -> None:
    statement = PgVectorStore.build_search_statement(
        knowledge_base_id=uuid4(),
        query_vector=[0.1] * 512,
        limit=15,
        filters=VectorSearchFilter(
            document_ids=(uuid4(),),
            file_type="pdf",
            page_number=12,
            section="重置设备",
        ),
    )
    compiled = str(statement.compile(dialect=postgresql.dialect()))
    assert "<=>" in compiled
    assert "document.status" in compiled
    assert "document.id IN" in compiled
    assert "document.file_type" in compiled
    assert compiled.count("@>") == 2
    assert "ORDER BY distance ASC" in compiled
