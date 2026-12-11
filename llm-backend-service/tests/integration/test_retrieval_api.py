from uuid import uuid4

from httpx import ASGITransport, AsyncClient

from app.api.v1.retrieval import get_retrieval_service
from app.core.config import Settings
from app.main import create_app
from app.rag.retrieval.types import RetrievalResult, RetrievalSearchResult


class StubRetrievalService:
    def __init__(self) -> None:
        self.calls = []

    async def search(self, **kwargs) -> RetrievalSearchResult:
        self.calls.append(kwargs)
        kb_id = kwargs["knowledge_base_id"]
        return RetrievalSearchResult(
            results=[
                RetrievalResult(
                    chunk_id=uuid4(),
                    document_id=uuid4(),
                    knowledge_base_id=kb_id,
                    filename="manual.md",
                    file_type="markdown",
                    chunk_index=0,
                    content="按住重置键十秒。",
                    token_count=9,
                    metadata={"section": "重置"},
                    retrieval_score=0.88,
                )
            ],
            query_model="qwen3-embedding:0.6b",
            embedding_ms=2.1,
            vector_search_ms=1.2,
            rerank_ms=0.1,
            retrieval_ms=3.5,
            rerank_applied=False,
            rerank_status="skipped",
            rerank_provider="none",
            applied_filters={"section": "重置"},
        )


async def test_retrieval_api_contract_and_filter_mapping() -> None:
    app = create_app(Settings(app_env="test", rate_limit_enabled=False, _env_file=None))
    service = StubRetrievalService()
    app.dependency_overrides[get_retrieval_service] = lambda: service
    kb_id = uuid4()
    document_id = uuid4()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/retrieval/search",
            headers={"X-User-ID": "user-a"},
            json={
                "knowledge_base_id": str(kb_id),
                "query": "  如何重置设备？  ",
                "top_k": 3,
                "similarity_threshold": 0.4,
                "document_ids": [str(document_id), str(document_id)],
                "metadata_filter": {"file_type": "markdown", "section": " 重置 "},
            },
        )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["results"][0]["retrieval_score"] == 0.88
    assert data["rerank_applied"] is False
    assert data["rerank_status"] == "skipped"
    assert data["rerank_provider"] == "none"
    assert data["results"][0]["rerank_score"] is None
    assert service.calls[0]["query"] == "如何重置设备？"
    assert service.calls[0]["filters"].document_ids == (document_id,)
    assert service.calls[0]["filters"].section == "重置"


async def test_retrieval_api_rejects_arbitrary_metadata_filter() -> None:
    app = create_app(Settings(app_env="test", rate_limit_enabled=False, _env_file=None))
    app.dependency_overrides[get_retrieval_service] = lambda: StubRetrievalService()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/retrieval/search",
            headers={"X-User-ID": "user-a"},
            json={
                "knowledge_base_id": str(uuid4()),
                "query": "test",
                "metadata_filter": {"sql": "DROP TABLE document_chunk"},
            },
        )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_retrieval_api_uses_deployment_defaults_when_omitted() -> None:
    app = create_app(
        Settings(
            app_env="test",
            rate_limit_enabled=False,
            rag_retrieval_default_top_k=7,
            rag_retrieval_default_similarity_threshold=0.42,
            _env_file=None,
        )
    )
    service = StubRetrievalService()
    app.dependency_overrides[get_retrieval_service] = lambda: service
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/retrieval/search",
            headers={"X-User-ID": "user-a"},
            json={"knowledge_base_id": str(uuid4()), "query": "test"},
        )
    assert response.status_code == 200
    assert service.calls[0]["top_k"] == 7
    assert service.calls[0]["similarity_threshold"] == 0.42
