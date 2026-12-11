from uuid import uuid4

from httpx import ASGITransport, AsyncClient

from app.api.v1.rag import get_rag_evaluation_service
from app.core.config import Settings
from app.main import create_app
from app.schemas.evaluation import (
    RAGEvaluationAggregate,
    RAGEvaluationResponse,
)


class StubEvaluationService:
    def __init__(self) -> None:
        self.calls = []

    async def run(self, **kwargs) -> RAGEvaluationResponse:
        self.calls.append(kwargs)
        request = kwargs["request"]
        return RAGEvaluationResponse(
            knowledge_base_id=request.knowledge_base_id,
            dataset_name=request.dataset_name,
            top_k=request.top_k or 5,
            similarity_threshold=request.similarity_threshold or 0.25,
            cases=[],
            aggregate=RAGEvaluationAggregate(
                case_count=0,
                recall_at_k=0,
                hit_rate_at_k=0,
                mrr=0,
                citation_validity=None,
                citation_source_accuracy=None,
                judge_status="not_evaluated",
            ),
        )


def make_app(service: StubEvaluationService):
    app = create_app(Settings(app_env="test", rate_limit_enabled=False, _env_file=None))
    app.dependency_overrides[get_rag_evaluation_service] = lambda: service
    return app


async def test_rag_evaluation_api_accepts_bounded_inline_cases() -> None:
    service = StubEvaluationService()
    app = make_app(service)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/rag/evaluation",
            headers={"X-User-ID": "user-a"},
            json={
                "knowledge_base_id": str(uuid4()),
                "cases": [
                    {
                        "case_id": "reset",
                        "question": "如何重置？",
                        "expected_content_markers": ["重置按钮"],
                    }
                ],
            },
        )
    assert response.status_code == 200
    assert response.json()["data"]["aggregate"]["judge_status"] == "not_evaluated"
    assert service.calls[0]["user_id"] == "user-a"


async def test_rag_evaluation_api_requires_exactly_one_case_source() -> None:
    service = StubEvaluationService()
    app = make_app(service)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/rag/evaluation",
            headers={"X-User-ID": "user-a"},
            json={
                "knowledge_base_id": str(uuid4()),
                "dataset_name": "phase9_smoke",
                "cases": [
                    {
                        "case_id": "reset",
                        "question": "如何重置？",
                        "expected_content_markers": ["按钮"],
                    }
                ],
            },
        )
    assert response.status_code == 422
    assert service.calls == []
