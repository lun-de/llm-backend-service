"""无状态 RAG：检索、Context、受控生成、引用校验和 Usage 记账。"""

import asyncio
import time
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, replace
from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.monitoring import MetricsRegistry
from app.core.request_context import request_id_context
from app.llm.exceptions import ProviderError, ProviderResponseError
from app.llm.model_router import ModelRouter
from app.llm.token_manager import TokenManager
from app.llm.types import GenerationRequest, LLMResponse, StreamEventType, TokenUsage
from app.rag.citations import CitationStreamFilter, filter_citations
from app.rag.context.prompt import RAGPromptBuilder
from app.rag.context.types import RAGPrompt, RAGSource
from app.rag.retrieval.service import RetrievalService
from app.rag.retrieval.types import RetrievalSearchResult
from app.rag.vector_store.base import VectorSearchFilter
from app.repositories.llm_log_repository import LLMLogRepository
from app.schemas.chat import UsageView
from app.schemas.rag import (
    RAGChatRequest,
    RAGAutoChatRequest,
    RAGChatResponse,
    RAGSourceView,
    RAGTimingView,
)


@dataclass(frozen=True, slots=True)
class RAGStreamEvent:
    event: str
    data: dict[str, Any]


class RAGService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        router: ModelRouter,
        retrieval: RetrievalService,
        prompt_builder: RAGPromptBuilder,
        settings: Settings,
        metrics: MetricsRegistry | None = None,
    ) -> None:
        self.session = session
        self.router = router
        self.retrieval = retrieval
        self.prompt_builder = prompt_builder
        self.settings = settings
        self.logs = LLMLogRepository(session)
        self.token_manager = TokenManager(sink=self.logs)
        self.metrics = metrics

    async def _retrieve(
        self, *, user_id: str, request: RAGChatRequest, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> RetrievalSearchResult:
        """RAG 问答复用同一 RetrievalService，因此 Top-K/阈值/Rerank 规则一致。"""

        metadata = request.metadata_filter
        return await self.retrieval.search(
            owner_id=user_id,
            knowledge_base_id=request.knowledge_base_id,
            query=request.question,
            top_k=(
                request.top_k
                if request.top_k is not None
                else self.settings.rag_retrieval_default_top_k
            ),
            similarity_threshold=(
                request.similarity_threshold
                if request.similarity_threshold is not None
                else self.settings.rag_retrieval_default_similarity_threshold
            ),
            filters=VectorSearchFilter(
                document_ids=tuple(request.document_ids),
                file_type=metadata.file_type,
                page_number=metadata.page_number,
                section=metadata.section,
            ),
            tenant_id=tenant_id,
            permissions=permissions,
        )

    def _build_prompt(
        self, request: RAGChatRequest, retrieval: RetrievalSearchResult
    ) -> tuple[RAGPrompt, float]:
        """把已按最终排名返回的多条 Chunk 构造成带 S# 映射的受控 Prompt。"""

        started = time.perf_counter()
        prompt = self.prompt_builder.build(
            question=request.question,
            results=retrieval.results,
            token_budget=self.settings.rag_context_token_budget,
            output_token_reserve=(
                request.max_output_tokens
                if request.max_output_tokens is not None
                else self.settings.rag_context_output_token_reserve
            ),
        )
        return prompt, (time.perf_counter() - started) * 1000

    def _generation_request(
        self, request: RAGChatRequest, prompt: RAGPrompt
    ) -> GenerationRequest:
        return GenerationRequest(
            model=request.model or self.settings.default_llm_model,
            input=[{"role": "user", "content": prompt.user_prompt}],
            instructions=prompt.system_prompt,
            temperature=request.temperature,
            max_output_tokens=prompt.output_token_reserve,
            metadata={
                "rag": "true",
                "knowledge_base_id": str(request.knowledge_base_id),
            },
        )

    @staticmethod
    def _source_views(sources: list[RAGSource]) -> list[RAGSourceView]:
        return [RAGSourceView(**asdict(source)) for source in sources]

    @staticmethod
    def _timing(
        retrieval: RetrievalSearchResult,
        *,
        context_ms: float,
        generation_ms: float,
        total_started: float,
    ) -> RAGTimingView:
        return RAGTimingView(
            embedding_ms=retrieval.embedding_ms,
            vector_search_ms=retrieval.vector_search_ms,
            rerank_ms=retrieval.rerank_ms,
            retrieval_ms=retrieval.retrieval_ms,
            context_ms=round(context_ms, 3),
            generation_ms=round(generation_ms, 3),
            total_ms=round((time.perf_counter() - total_started) * 1000, 3),
        )

    def _no_result(
        self,
        retrieval: RetrievalSearchResult,
        *,
        context_ms: float,
        total_started: float,
    ) -> RAGChatResponse:
        result = RAGChatResponse(
            answer=self.settings.rag_no_result_message,
            model=None,
            sources=[],
            usage=UsageView.from_usage(TokenUsage()),
            timing=self._timing(
                retrieval,
                context_ms=context_ms,
                generation_ms=0,
                total_started=total_started,
            ),
            grounded=False,
            query_model=retrieval.query_model,
            rerank_applied=retrieval.rerank_applied,
            rerank_status=retrieval.rerank_status,
            rerank_provider=retrieval.rerank_provider,
        )
        if self.metrics is not None:
            self.metrics.rag_finished(
                seconds=result.timing.total_ms / 1000,
                no_result=True,
                invalid_citations=0,
            )
        return result

    async def _record_success(
        self,
        *,
        user_id: str,
        llm_request_id: str,
        response: LLMResponse,
        latency_ms: int,
    ) -> None:
        await self.token_manager.record(
            request_id=llm_request_id,
            user_id=user_id,
            conversation_id=None,
            model=response.model,
            usage=response.usage,
            latency_ms=latency_ms,
        )
        await self.session.commit()

    async def _record_failure(
        self,
        *,
        user_id: str,
        request: RAGChatRequest,
        llm_request_id: str,
        started: float,
        error: ProviderError,
    ) -> None:
        await self.session.rollback()
        try:
            await self.logs.save_failure(
                request_id=llm_request_id,
                conversation_id=None,
                user_id=user_id,
                model=self.router.select_model(
                    scenario="rag", requested_model=request.model
                ),
                latency_ms=round((time.perf_counter() - started) * 1000),
                error_message=f"{error.code}: {error}",
            )
            await self.session.commit()
        except Exception:
            await self.session.rollback()

    @staticmethod
    def _public_provider_error(error: ProviderError) -> AppError:
        status_code = 503 if error.retryable or error.code == "PROVIDER_CONFIGURATION_ERROR" else 502
        return AppError(
            "RAG_PROVIDER_ERROR",
            "The model service could not complete the RAG request",
            status_code=status_code,
            details={"provider_code": error.code, "retryable": error.retryable},
        )

    async def ask(
        self, *, user_id: str, request: RAGChatRequest, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> RAGChatResponse:
        """执行普通 RAG 问答；公开调用方只接收最终响应。"""

        response, _ = await self.ask_with_trace(user_id=user_id, request=request, tenant_id=tenant_id, permissions=permissions)
        return response

    async def ask_with_trace(
        self, *, user_id: str, request: RAGChatRequest, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> tuple[RAGChatResponse, RetrievalSearchResult]:
        """执行一次线上同款问答，并向评估模块返回同一次检索轨迹。

        Evaluation 因此不必为 Recall/MRR 再检索一次，也能保证指标对应模型
        真正看到的候选，避免本地 Ollama 在 Embedding/Chat 模型间重复切换。
        """

        total_started = time.perf_counter()
        retrieval = await self._retrieve(user_id=user_id, request=request, tenant_id=tenant_id, permissions=permissions)
        return await self._answer_from_retrieval(
            user_id=user_id, request=request, retrieval=retrieval, total_started=total_started
        )

    async def _answer_from_retrieval(
        self,
        *,
        user_id: str,
        request: RAGChatRequest,
        retrieval: RetrievalSearchResult,
        total_started: float,
    ) -> tuple[RAGChatResponse, RetrievalSearchResult]:
        """把已完成的检索结果组装成 Context，并只调用一次模型。"""

        if not retrieval.results:
            return (
                self._no_result(retrieval, context_ms=0, total_started=total_started),
                retrieval,
            )

        prompt, context_ms = self._build_prompt(request, retrieval)
        if not prompt.context.sources:
            return (
                self._no_result(
                    retrieval, context_ms=context_ms, total_started=total_started
                ),
                retrieval,
            )

        generation = self._generation_request(request, prompt)
        llm_request_id = str(uuid4())
        generation_started = time.perf_counter()
        try:
            response = await self.router.generate(
                generation,
                scenario="rag",
                requested_model=request.model,
            )
        except ProviderError as error:
            await self._record_failure(
                user_id=user_id,
                request=request,
                llm_request_id=llm_request_id,
                started=generation_started,
                error=error,
            )
            raise self._public_provider_error(error) from error

        generation_ms = (time.perf_counter() - generation_started) * 1000
        citations = filter_citations(response.text, prompt.context.sources)
        await self._record_success(
            user_id=user_id,
            llm_request_id=llm_request_id,
            response=response,
            latency_ms=round(generation_ms),
        )
        result = RAGChatResponse(
            answer=citations.text,
            model=response.model,
            sources=self._source_views(citations.sources),
            usage=UsageView.from_usage(response.usage),
            timing=self._timing(
                retrieval,
                context_ms=context_ms,
                generation_ms=generation_ms,
                total_started=total_started,
            ),
            grounded=bool(citations.sources),
            query_model=retrieval.query_model,
            rerank_applied=retrieval.rerank_applied,
            rerank_status=retrieval.rerank_status,
            rerank_provider=retrieval.rerank_provider,
            invalid_citation_count=citations.invalid_count,
        )
        if self.metrics is not None:
            self.metrics.rag_finished(
                seconds=result.timing.total_ms / 1000,
                no_result=False,
                invalid_citations=citations.invalid_count,
            )
        return result, retrieval

    async def auto_ask(
        self, *, user_id: str, request: RAGAutoChatRequest, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> RAGChatResponse:
        """自动遍历当前用户的知识库，合并 Top-K 后生成一个有引用的回答。

        第一版为了复用现有权限和过滤逻辑，按知识库逐个召回再合并；仍然只
        进行一次 Qwen 生成。后续可把多个知识库的向量召回下沉为一次 SQL。
        """

        total_started = time.perf_counter()
        knowledge_bases = await self.retrieval.knowledge_bases.list_accessible(
            user_id, limit=100, offset=0, tenant_id=tenant_id, action="read", admin="knowledge_base:manage_acl" in permissions
        )
        top_k = request.top_k or self.settings.rag_retrieval_default_top_k
        threshold = (
            request.similarity_threshold
            if request.similarity_threshold is not None
            else self.settings.rag_retrieval_default_similarity_threshold
        )
        all_results = []
        query_model = self.settings.rag_embedding_model
        embedding_ms = vector_search_ms = rerank_ms = retrieval_ms = 0.0
        rerank_applied = False
        rerank_provider = "none"
        for knowledge_base in knowledge_bases:
            scoped = RAGChatRequest(
                knowledge_base_id=knowledge_base.id,
                question=request.question,
                top_k=top_k,
                similarity_threshold=threshold,
                model=request.model,
                temperature=request.temperature,
                max_output_tokens=request.max_output_tokens,
            )
            found = await self._retrieve(user_id=user_id, request=scoped, tenant_id=tenant_id, permissions=permissions)
            all_results.extend(found.results)
            query_model = found.query_model
            embedding_ms += found.embedding_ms
            vector_search_ms += found.vector_search_ms
            rerank_ms += found.rerank_ms
            retrieval_ms += found.retrieval_ms
            rerank_applied = rerank_applied or found.rerank_applied
            if found.rerank_applied:
                rerank_provider = found.rerank_provider

        ordered = sorted(
            all_results,
            key=lambda item: (
                -(item.rerank_score if item.rerank_score is not None else item.retrieval_score),
                item.filename,
                item.chunk_index,
            ),
        )[:top_k]
        merged = RetrievalSearchResult(
            results=[replace(item, original_rank=index, reranked_rank=index) for index, item in enumerate(ordered, 1)],
            query_model=query_model,
            embedding_ms=round(embedding_ms, 3),
            vector_search_ms=round(vector_search_ms, 3),
            rerank_ms=round(rerank_ms, 3),
            retrieval_ms=round(retrieval_ms, 3),
            rerank_applied=rerank_applied,
            rerank_status="applied" if rerank_applied else "skipped",
            rerank_provider=rerank_provider,
            applied_filters={"knowledge_base_scope": "all_owned", "tenant_enforced": True},
        )
        scoped_request = RAGChatRequest(
            knowledge_base_id=(knowledge_bases[0].id if knowledge_bases else uuid4()),
            question=request.question,
            top_k=top_k,
            similarity_threshold=threshold,
            model=request.model,
            temperature=request.temperature,
            max_output_tokens=request.max_output_tokens,
        )
        result, _ = await self._answer_from_retrieval(
            user_id=user_id,
            request=scoped_request,
            retrieval=merged,
            total_started=total_started,
        )
        return result

    async def stream(
        self, *, user_id: str, request: RAGChatRequest, tenant_id: str = "dev-tenant", permissions: frozenset[str] = frozenset()
    ) -> AsyncIterator[RAGStreamEvent]:
        """检索错误在建立 SSE 前返回 HTTP；模型阶段错误使用 SSE error 事件。"""

        total_started = time.perf_counter()
        public_request_id = request_id_context.get()
        retrieval = await self._retrieve(user_id=user_id, request=request, tenant_id=tenant_id, permissions=permissions)
        prompt: RAGPrompt | None = None
        context_ms = 0.0
        if retrieval.results:
            prompt, context_ms = self._build_prompt(request, retrieval)
        no_result = prompt is None or not prompt.context.sources

        async def events() -> AsyncIterator[RAGStreamEvent]:
            yield RAGStreamEvent(
                "rag_start",
                {
                    "request_id": public_request_id,
                    "knowledge_base_id": str(request.knowledge_base_id),
                },
            )
            context_sources = [] if prompt is None else prompt.context.sources
            yield RAGStreamEvent(
                "retrieval_completed",
                {
                    "sources": [item.model_dump(mode="json") for item in self._source_views(context_sources)],
                    "retrieval_ms": retrieval.retrieval_ms,
                    "rerank_ms": retrieval.rerank_ms,
                    "rerank_status": retrieval.rerank_status,
                },
            )
            if no_result:
                result = self._no_result(
                    retrieval, context_ms=context_ms, total_started=total_started
                )
                yield RAGStreamEvent(
                    "rag_end",
                    {"request_id": public_request_id, **result.model_dump(mode="json")},
                )
                return

            assert prompt is not None
            generation = self._generation_request(request, prompt)
            llm_request_id = str(uuid4())
            generation_started = time.perf_counter()
            citation_filter = CitationStreamFilter(prompt.context.sources)
            filtered_parts: list[str] = []
            completed: LLMResponse | None = None
            raw_delta_seen = False
            try:
                async for event in self.router.stream(
                    generation,
                    scenario="rag",
                    requested_model=request.model,
                ):
                    if event.type == StreamEventType.TEXT_DELTA and event.delta is not None:
                        raw_delta_seen = True
                        filtered = citation_filter.feed(event.delta)
                        if filtered:
                            filtered_parts.append(filtered)
                            yield RAGStreamEvent("content_delta", {"delta": filtered})
                    elif event.type == StreamEventType.COMPLETED:
                        completed = event.response
                if completed is None:
                    raise ProviderResponseError(
                        "Model stream ended without a completed response"
                    )

                if raw_delta_seen:
                    tail = citation_filter.finish()
                    if tail:
                        filtered_parts.append(tail)
                        yield RAGStreamEvent("content_delta", {"delta": tail})
                    answer = "".join(filtered_parts).strip()
                    sources = citation_filter.selected
                    invalid_count = citation_filter.invalid_count
                else:
                    citations = filter_citations(
                        completed.text, prompt.context.sources
                    )
                    answer = citations.text
                    sources = citations.sources
                    invalid_count = citations.invalid_count
                    if answer:
                        yield RAGStreamEvent("content_delta", {"delta": answer})

                generation_ms = (time.perf_counter() - generation_started) * 1000
                await self._record_success(
                    user_id=user_id,
                    llm_request_id=llm_request_id,
                    response=completed,
                    latency_ms=round(generation_ms),
                )
                result = RAGChatResponse(
                    answer=answer,
                    model=completed.model,
                    sources=self._source_views(sources),
                    usage=UsageView.from_usage(completed.usage),
                    timing=self._timing(
                        retrieval,
                        context_ms=context_ms,
                        generation_ms=generation_ms,
                        total_started=total_started,
                    ),
                    grounded=bool(sources),
                    query_model=retrieval.query_model,
                    rerank_applied=retrieval.rerank_applied,
                    rerank_status=retrieval.rerank_status,
                    rerank_provider=retrieval.rerank_provider,
                    invalid_citation_count=invalid_count,
                )
                if self.metrics is not None:
                    self.metrics.rag_finished(
                        seconds=result.timing.total_ms / 1000,
                        no_result=False,
                        invalid_citations=invalid_count,
                    )
                yield RAGStreamEvent(
                    "rag_end",
                    {"request_id": public_request_id, **result.model_dump(mode="json")},
                )
            except asyncio.CancelledError:
                await self.session.rollback()
                raise
            except ProviderError as error:
                await self._record_failure(
                    user_id=user_id,
                    request=request,
                    llm_request_id=llm_request_id,
                    started=generation_started,
                    error=error,
                )
                public = self._public_provider_error(error)
                yield RAGStreamEvent(
                    "error",
                    {
                        "request_id": public_request_id,
                        "code": public.code,
                        "message": public.message,
                        "details": public.details,
                    },
                )

        return events()
