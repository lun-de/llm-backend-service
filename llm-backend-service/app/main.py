"""FastAPI 应用工厂：组装中间件、路由以及进程生命周期资源。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.chat import router as chat_router
from app.api.v1.agents import router as agents_router
from app.api.v1.conversation import router as conversation_router
from app.api.v1.health import router as health_router
from app.api.v1.document import router as document_router
from app.api.v1.knowledge_base import router as knowledge_base_router
from app.api.v1.metrics import router as metrics_router
from app.api.v1.memories import router as memories_router
from app.api.v1.multi_agents import router as multi_agents_router
from app.api.v1.retrieval import router as retrieval_router
from app.api.v1.rag import router as rag_router
from app.api.v1.security import router as security_router
from app.api.v1.tools import router as tools_router
from app.api.v1.error_collection import router as error_collection_router
from app.api.v1.workflows import approval_router, router as workflows_router
from app.api.v1.auth import router as auth_router
from app.api.v1.security_groups import router as security_groups_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.monitoring import MetricsRegistry
from app.core.rate_limit import RedisRateLimiter
from app.db.redis import close_redis, redis_client
from app.db.session import close_database
from app.embedding.factory import build_embedding_service
from app.rag.context.builder import RAGContextBuilder
from app.rag.context.prompt import RAGPromptBuilder
from app.rag.rerank.factory import build_reranker
from app.agent.factory import get_agent_runtime
from app.db.session import SessionFactory
from app.services.agent_service import AgentTaskManager
from app.memory.hooks import build_agent_memory_hook
from app.multi_agent.registry import build_agent_registry
from app.tools.factory import get_tool_registry
from app.workflow.bootstrap import build_workflow_runtime
from app.integrations.gmail.client import GmailApiClient
from app.integrations.mcp.factory import build_error_collection_client
from app.services.oncall_report_service import OncallReportService
from app.services.report_scheduler import DailyReportScheduler


def create_app(settings: Settings | None = None) -> FastAPI:
    """创建可独立测试的 FastAPI 实例，避免把应用组装写死在全局变量里。"""

    config = settings or get_settings()
    configure_logging(config.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # 数据库引擎与 Redis 客户端是进程级资源，应用退出时统一释放。
        if config.workflow_enabled:
            await app.state.workflow_runtime.setup()
        if app.state.report_scheduler is not None:
            app.state.report_scheduler.start()
        yield
        if app.state.report_scheduler is not None:
            await app.state.report_scheduler.close()
        await app.state.agent_task_manager.close()
        if config.workflow_enabled:
            await app.state.workflow_runtime.close()
        await close_redis()
        await close_database()

    app = FastAPI(
        title=config.app_name,
        version="0.1.0",
        debug=config.app_debug,
        lifespan=lifespan,
    )
    app.state.settings = config
    app.state.embedding_service = build_embedding_service(config)
    app.state.reranker = build_reranker(config)
    app.state.rag_context_builder = RAGContextBuilder(
        excerpt_chars=config.rag_context_excerpt_chars
    )
    app.state.rag_prompt_builder = RAGPromptBuilder(app.state.rag_context_builder)
    app.state.metrics = MetricsRegistry()
    app.state.agent_task_manager = AgentTaskManager(
        runtime=get_agent_runtime(),
        session_factory=SessionFactory,
        metrics=app.state.metrics if config.metrics_enabled else None,
        settings=config,
        memory_hook_factory=build_agent_memory_hook,
    )
    # Agent Definition 在启动装配时完成校验和冻结；运行期只允许查询及更新健康状态。
    app.state.multi_agent_registry = build_agent_registry(get_tool_registry())
    app.state.workflow_runtime = build_workflow_runtime(config)
    # 前端事件页通过该后端代理访问 MCP，浏览器永远不接触 MCP Token。
    app.state.error_collection_client = build_error_collection_client(config)
    app.state.report_scheduler = None
    if config.error_collection_report_enabled:
        if not config.error_collection_enabled:
            raise ValueError("ERROR_COLLECTION_ENABLED must be true for daily reports")
        if config.error_collection_report_recipient is None:
            raise ValueError("ERROR_COLLECTION_REPORT_RECIPIENT is required for daily reports")
        if config.error_collection_gmail_access_token is None:
            raise ValueError("ERROR_COLLECTION_GMAIL_ACCESS_TOKEN is required for daily reports")
        mcp_client = build_error_collection_client(config)
        if mcp_client is None:
            raise ValueError("Error collection MCP client could not be configured")
        report_service = OncallReportService(mcp_client, max_events=config.agent_event_page_max_size)
        gmail = GmailApiClient(
            base_url=config.error_collection_gmail_api_base_url,
            access_token=config.error_collection_gmail_access_token.get_secret_value(),
            user_id=config.error_collection_gmail_user_id,
        )

        async def send_daily_report() -> None:
            markdown = await report_service.build_daily_report()
            await gmail.send_markdown(
                to=config.error_collection_report_recipient or "",
                subject="值班日报：事件列表（未完成与已完成）",
                markdown=markdown,
            )

        app.state.report_scheduler = DailyReportScheduler(
            timezone=config.error_collection_report_timezone,
            hour=config.error_collection_report_hour,
            minute=config.error_collection_report_minute,
            send=send_daily_report,
        )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Request-ID", "X-User-ID"],
    )
    app.add_middleware(
        RequestContextMiddleware,
        settings=config,
        rate_limiter=RedisRateLimiter(
            redis_client,
            limit=config.rate_limit_requests,
            window_seconds=config.rate_limit_window_seconds,
            fail_open=config.rate_limit_fail_open,
        ),
        metrics=app.state.metrics if config.metrics_enabled else None,
    )
    register_exception_handlers(app)
    app.include_router(health_router, prefix="/api/v1")
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(conversation_router, prefix="/api/v1")
    app.include_router(knowledge_base_router, prefix="/api/v1")
    app.include_router(document_router, prefix="/api/v1")
    app.include_router(retrieval_router, prefix="/api/v1")
    app.include_router(rag_router, prefix="/api/v1")
    app.include_router(chat_router, prefix="/api/v1")
    app.include_router(agents_router, prefix="/api/v1")
    app.include_router(memories_router, prefix="/api/v1")
    app.include_router(tools_router, prefix="/api/v1")
    app.include_router(error_collection_router, prefix="/api/v1")
    app.include_router(security_router, prefix="/api/v1")
    app.include_router(security_groups_router, prefix="/api/v1")
    if config.workflow_enabled:
        app.include_router(workflows_router, prefix="/api/v1")
        app.include_router(approval_router, prefix="/api/v1")
        app.include_router(multi_agents_router, prefix="/api/v1")
    if config.metrics_enabled:
        app.include_router(metrics_router)
    return app


# Uvicorn 默认导入的生产应用；测试可以调用 create_app 注入独立配置。
app = create_app()
