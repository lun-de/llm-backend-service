"""环境变量驱动的集中配置；业务代码不得直接读取 os.environ。"""

from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """从环境变量和可选 `.env` 加载并校验的应用配置。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    # Web 应用与日志配置。
    app_name: str = "LLM Backend Service"
    app_env: Literal["development", "test", "production"] = "development"
    app_debug: bool = False
    app_host: str = "0.0.0.0"
    app_port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = "INFO"

    # Phase 7 HTTP 工程化保护。测试环境默认由应用工厂自动跳过限流，避免依赖外部 Redis。
    request_timeout_seconds: float = Field(default=120.0, gt=0, le=1800)
    request_max_concurrency: int = Field(default=100, ge=1, le=10_000)
    request_concurrency_wait_seconds: float = Field(default=1.0, gt=0, le=60)
    rate_limit_enabled: bool = True
    rate_limit_requests: int = Field(default=60, ge=1, le=1_000_000)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=86_400)
    rate_limit_fail_open: bool = True
    metrics_enabled: bool = True

    # PostgreSQL、Redis 连接及连接池配置。
    database_url: str = "postgresql+asyncpg://llm:llm@localhost:5432/llm_backend"
    redis_url: str = "redis://localhost:6379/0"
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=20, ge=0, le=200)
    db_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    redis_connect_timeout_seconds: float = Field(default=3.0, gt=0, le=60)

    # Phase 12 Workflow：业务任务使用 SQLAlchemy；LangGraph Checkpoint 使用
    # psycopg 独立连接池，避免把请求级 AsyncSession 跨协程或跨节点共享。
    workflow_enabled: bool = True
    workflow_dispatcher: Literal["in_process", "postgres"] = "in_process"
    workflow_checkpoint_backend: Literal["memory", "postgres"] = "memory"
    workflow_checkpoint_database_url: SecretStr | None = None
    workflow_checkpoint_pool_min_size: int = Field(default=1, ge=1, le=20)
    workflow_checkpoint_pool_max_size: int = Field(default=5, ge=1, le=100)
    workflow_worker_poll_seconds: float = Field(default=1.0, gt=0, le=60)
    workflow_worker_lease_seconds: int = Field(default=60, ge=5, le=3600)
    workflow_worker_heartbeat_seconds: int = Field(default=15, ge=1, le=600)
    workflow_max_concurrent_tasks: int = Field(default=4, ge=1, le=100)
    workflow_recursion_limit: int = Field(default=100, ge=1, le=1000)

    # Phase 13 Multi-Agent 部署级硬上限；客户端 policy 只能向下收紧。
    multi_agent_max_tasks: int = Field(default=32, ge=1, le=128)
    multi_agent_max_parallel_agents: int = Field(default=4, ge=1, le=16)
    multi_agent_max_depth: int = Field(default=3, ge=0, le=8)
    multi_agent_max_rounds: int = Field(default=4, ge=1, le=10)
    multi_agent_max_attempts_per_task: int = Field(default=2, ge=1, le=5)
    multi_agent_max_execution_seconds: int = Field(default=900, ge=1, le=7200)
    multi_agent_max_llm_calls: int = Field(default=64, ge=1, le=1000)
    multi_agent_max_total_tokens: int = Field(default=100_000, ge=1, le=10_000_000)
    multi_agent_max_estimated_cost: float | None = Field(default=None, gt=0)

    # 开发身份与浏览器跨域配置。dev_default_user_id 不能当作生产认证。
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://localhost:5173"]
    )
    dev_default_user_id: str | None = "dev-user"
    # Phase 14：开发身份固定映射到受控租户；生产只接受服务端验证的 Bearer Token。
    security_dev_tenant_id: str = Field(default="dev-tenant", min_length=1, max_length=128)
    security_dev_permissions: frozenset[str] = frozenset()
    security_jwt_hs256_secret: SecretStr | None = None
    security_jwt_issuer: str | None = None
    security_jwt_audience: str | None = None
    auth_login_password: SecretStr = SecretStr("dev-password")
    # LLM Provider、重试、并发和场景路由配置。
    llm_provider: Literal["openai", "local_qwen"] = "local_qwen"
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-5-mini"
    openai_fallback_model: str | None = None
    openai_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    openai_max_retries: int = Field(default=2, ge=0, le=10)
    openai_max_concurrency: int = Field(default=10, ge=1, le=1000)
    local_qwen_base_url: str = "http://127.0.0.1:11434/v1"
    local_qwen_api_key: SecretStr = SecretStr("ollama")
    local_qwen_model: str = "qwen3:8b"
    local_qwen_timeout_seconds: float = Field(default=180.0, gt=0, le=1800)
    local_qwen_max_retries: int = Field(default=1, ge=0, le=10)
    local_qwen_max_concurrency: int = Field(default=2, ge=1, le=100)
    local_qwen_reasoning_effort: Literal["none", "low", "medium", "high"] = "none"
    llm_model_routes: dict[str, str] = Field(default_factory=dict)

    # Chat 上下文窗口配置；预算只约束调用前的输入上下文。
    chat_context_max_turns: int = Field(default=10, ge=1, le=100)
    chat_context_token_budget: int = Field(default=8_000, ge=128, le=1_000_000)
    chat_default_max_output_tokens: int = Field(default=1_024, ge=1, le=100_000)
    chat_default_system_prompt: str = "You are a helpful assistant."

    # 结构化输出使用独立提示词，避免普通聊天和 JSON 契约相互污染。
    structured_default_system_prompt: str = (
        "你是订单分析助手。请只根据用户提供的信息生成 OrderAnalysis；"
        "信息不足时进行合理分析，但不得添加 Schema 之外的字段。"
    )

    # Phase 11.3 Memory Extraction：Provider 继续负责网络重试，本层限制结构重试和总时长。
    memory_extraction_max_messages: int = Field(default=20, ge=1, le=100)
    memory_extraction_max_candidates: int = Field(default=8, ge=1, le=20)
    memory_extraction_max_input_chars: int = Field(default=20_000, ge=256, le=100_000)
    memory_extraction_max_output_tokens: int = Field(default=2_048, ge=128, le=20_000)
    memory_extraction_timeout_seconds: float = Field(default=120.0, gt=0, le=1_800)
    memory_extraction_validation_retries: int = Field(default=1, ge=0, le=3)

    # Phase 11.4 Memory Classification：重要性与置信度使用独立阈值。
    memory_classification_long_term_importance_threshold: float = Field(
        default=0.60, ge=0, le=1
    )
    memory_classification_long_term_confidence_threshold: float = Field(
        default=0.80, ge=0, le=1
    )
    memory_classification_short_term_importance_threshold: float = Field(
        default=0.30, ge=0, le=1
    )
    memory_classification_short_term_confidence_threshold: float = Field(
        default=0.50, ge=0, le=1
    )
    memory_classification_short_term_ttl_seconds: int = Field(
        default=1_800, ge=60, le=86_400
    )
    memory_classification_max_short_term_ttl_seconds: int = Field(
        default=86_400, ge=60, le=604_800
    )

    # Phase 11.6 Memory Retrieval：召回上限、最低相关性和归一化排序权重。
    memory_retrieval_default_top_k: int = Field(default=5, ge=1, le=100)
    memory_retrieval_max_top_k: int = Field(default=50, ge=1, le=100)
    memory_retrieval_oversample_factor: int = Field(default=4, ge=1, le=20)
    memory_retrieval_minimum_relevance: float = Field(default=0.25, ge=0, le=1)
    memory_retrieval_semantic_weight: float = Field(default=0.45, ge=0, le=1)
    memory_retrieval_keyword_weight: float = Field(default=0.25, ge=0, le=1)
    memory_retrieval_importance_weight: float = Field(default=0.12, ge=0, le=1)
    memory_retrieval_confidence_weight: float = Field(default=0.10, ge=0, le=1)
    memory_retrieval_recency_weight: float = Field(default=0.05, ge=0, le=1)
    memory_retrieval_access_weight: float = Field(default=0.03, ge=0, le=1)
    memory_retrieval_recency_half_life_days: float = Field(
        default=30.0, gt=0, le=3_650
    )
    memory_retrieval_access_half_life_days: float = Field(
        default=7.0, gt=0, le=365
    )

    # Phase 11.7 Memory Management：语义去重/冲突阈值和用户可调上限。
    memory_management_duplicate_similarity_threshold: float = Field(
        default=0.92, ge=0, le=1
    )
    memory_management_conflict_similarity_threshold: float = Field(
        default=0.75, ge=0, le=1
    )
    memory_management_candidate_limit: int = Field(default=10, ge=1, le=100)
    memory_user_context_token_budget_max: int = Field(
        default=8_000, ge=128, le=1_000_000
    )

    # Phase 5 工具循环、超时和白名单配置。
    tool_timeout_seconds: float = Field(default=5.0, gt=0, le=300)
    tool_max_concurrency: int = Field(default=4, ge=1, le=100)
    tool_max_result_bytes: int = Field(
        default=256 * 1024, ge=1_024, le=10 * 1024 * 1024
    )
    tool_max_calls: int = Field(default=8, ge=1, le=100)
    tool_max_rounds: int = Field(default=4, ge=1, le=20)
    tool_allowed_names: list[str] = Field(
        default_factory=lambda: [
            "query_order_count",
            "query_order_amount",
            "query_reconciliation_status",
            "knowledge_search",
            "error_collection_patrol",
            "error_collection_search",
            "error_collection_ingest",
            "error_collection_review",
            "error_collection_event_search_unresolved",
            "error_collection_event_search_completed",
            "error_collection_event_get",
            "error_collection_event_update",
            "error_collection_event_close",
        ]
    )

    # Phase 10.11 Agent API 服务端硬上限。请求参数只能取更小值，不能扩大配额。
    agent_max_steps: int = Field(default=10, ge=1, le=100)
    agent_max_tool_calls: int = Field(default=20, ge=1, le=200)
    agent_timeout_seconds: float = Field(default=1800.0, gt=0, le=3600)
    agent_max_retries: int = Field(default=2, ge=0, le=10)
    agent_max_plan_steps: int = Field(default=20, ge=1, le=50)
    agent_max_replans: int = Field(default=2, ge=0, le=5)
    agent_event_page_max_size: int = Field(default=200, ge=1, le=1000)

    # Phase 9 RAG 基线。Knowledge Base 创建时会冻结一份配置快照。
    rag_storage_root: Path = Path("data/documents")
    rag_max_document_bytes: int = Field(default=10 * 1024 * 1024, ge=1, le=1024**3)
    rag_embedding_provider: str = "local_qwen"
    rag_embedding_base_url: str = "http://127.0.0.1:11434/v1"
    rag_embedding_api_key: SecretStr = SecretStr("ollama")
    rag_embedding_model: str = "qwen3-embedding:0.6b"
    # 第一版数据库向量列将在 Phase 9.4 固定为 vector(512)，这里禁止环境变量漂移。
    rag_embedding_dimension: int = Field(default=512, ge=512, le=512)
    rag_embedding_timeout_seconds: float = Field(default=120.0, gt=0, le=1800)
    rag_embedding_max_retries: int = Field(default=2, ge=0, le=10)
    rag_embedding_max_concurrency: int = Field(default=2, ge=1, le=100)
    rag_embedding_batch_size: int = Field(default=32, ge=1, le=2048)
    # Phase 9.5 检索参数。客户端 top_k 仍受 max_top_k 的 Schema 上限约束。
    rag_retrieval_default_top_k: int = Field(default=5, ge=1, le=100)
    rag_retrieval_max_top_k: int = Field(default=50, ge=1, le=100)
    rag_retrieval_oversample_factor: int = Field(default=3, ge=1, le=20)
    rag_retrieval_default_similarity_threshold: float = Field(
        default=0.25, ge=-1.0, le=1.0
    )
    # Phase 9.6：没有真实服务配置时必须明确跳过，不能启用测试 Mock。
    rag_rerank_provider: Literal["none"] = "none"
    rag_context_token_budget: int = Field(default=6000, ge=256, le=1_000_000)
    rag_context_output_token_reserve: int = Field(default=1024, ge=0, le=100_000)
    rag_context_excerpt_chars: int = Field(default=300, ge=1, le=10_000)
    rag_no_result_message: str = "知识库中没有找到足够依据。"
    # Phase 9.8：数据集只从受控目录读取；批量上限防止接口成为无界模型调用入口。
    rag_evaluation_dataset_root: Path = Path("data/rag_evaluation")
    rag_evaluation_max_cases: int = Field(default=20, ge=1, le=100)
    rag_default_chunk_strategy: Literal["fixed_size", "sliding_window", "paragraph"] = "fixed_size"
    rag_default_chunk_size: int = Field(default=800, ge=1, le=100_000)
    rag_default_chunk_overlap: int = Field(default=120, ge=0, le=99_999)

    # 生产错误日志收集：默认关闭，避免未配置 Token 时误暴露外部工具。
    # Docker 中通过 host.docker.internal 访问宿主机上的 error_collection MCP。
    error_collection_enabled: bool = False
    error_collection_mcp_url: str = "http://host.docker.internal:8080/mcp"
    error_collection_mcp_token: SecretStr = SecretStr("")
    error_collection_mcp_protocol_version: str = "2026-07-28"
    error_collection_mcp_timeout_seconds: float = Field(default=30.0, gt=0, le=600)
    error_collection_mcp_max_retries: int = Field(default=2, ge=0, le=5)
    error_collection_carbon_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    error_collection_carbon_max_retries: int = Field(default=2, ge=0, le=5)
    error_collection_carbon_poll_interval_seconds: float = Field(default=1.0, gt=0, le=30)
    error_collection_carbon_max_polls: int = Field(default=600, ge=1, le=3600)
    error_collection_patrol_timeout_seconds: float = Field(default=900.0, gt=0, le=1800)
    error_collection_carbon_max_message_chars: int = Field(default=10_000, ge=256, le=100_000)
    error_collection_carbon_host: str = "https://credit.log.shopee.io"
    # Carbon 凭证直接复用现有 credit-log Skill 的环境变量，不新增第二套命名。
    credit_log_token_id: SecretStr | None = None
    credit_log_token_th: SecretStr | None = None
    credit_log_token_ph: SecretStr | None = None
    credit_log_token_sg: SecretStr | None = None
    credit_log_token_my: SecretStr | None = None
    credit_log_token_br: SecretStr | None = None
    credit_log_token_vn: SecretStr | None = None
    credit_log_token_mx: SecretStr | None = None
    error_collection_carbon_mapping_path: Path | None = None
    error_collection_report_timezone: str = "Asia/Shanghai"
    error_collection_report_hour: int = Field(default=18, ge=0, le=23)
    error_collection_report_minute: int = Field(default=0, ge=0, le=59)
    error_collection_report_recipient: str | None = None
    error_collection_report_enabled: bool = False
    error_collection_gmail_api_base_url: str = "https://gmail.googleapis.com/gmail/v1"
    error_collection_gmail_access_token: SecretStr | None = None
    error_collection_gmail_user_id: str = "me"

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("LOG_LEVEL must be a valid Python logging level")
        return normalized

    @field_validator("dev_default_user_id")
    @classmethod
    def forbid_production_default_user(cls, value: str | None, info: object) -> str | None:
        # 生产环境禁用开发身份的规则由 security 依赖执行，避免字段解析顺序削弱校验。
        return value

    @model_validator(mode="after")
    def validate_rag_context_budget(self) -> Self:
        if self.rag_context_output_token_reserve >= self.rag_context_token_budget:
            raise ValueError(
                "RAG_CONTEXT_OUTPUT_TOKEN_RESERVE must be smaller than "
                "RAG_CONTEXT_TOKEN_BUDGET"
            )
        if self.memory_retrieval_default_top_k > self.memory_retrieval_max_top_k:
            raise ValueError(
                "MEMORY_RETRIEVAL_DEFAULT_TOP_K cannot exceed the maximum"
            )
        retrieval_weight = (
            self.memory_retrieval_semantic_weight
            + self.memory_retrieval_keyword_weight
            + self.memory_retrieval_importance_weight
            + self.memory_retrieval_confidence_weight
            + self.memory_retrieval_recency_weight
            + self.memory_retrieval_access_weight
        )
        if retrieval_weight <= 0:
            raise ValueError("at least one Memory Retrieval weight must be positive")
        if (
            self.memory_management_conflict_similarity_threshold
            > self.memory_management_duplicate_similarity_threshold
        ):
            raise ValueError(
                "Memory conflict threshold cannot exceed duplicate threshold"
            )
        if self.workflow_checkpoint_pool_min_size > self.workflow_checkpoint_pool_max_size:
            raise ValueError("Workflow checkpoint pool min size cannot exceed max size")
        if self.workflow_worker_heartbeat_seconds >= self.workflow_worker_lease_seconds:
            raise ValueError("Workflow heartbeat interval must be shorter than lease")
        if self.app_env == "production" and self.workflow_enabled:
            if self.workflow_checkpoint_backend != "postgres":
                raise ValueError("Production Workflow must use PostgreSQL Checkpointer")
            if self.workflow_dispatcher != "postgres":
                raise ValueError("Production Workflow must use PostgreSQL dispatcher")
        return self

    @property
    def workflow_psycopg_url(self) -> str:
        """返回官方 Checkpointer 使用的 URL，不泄露 SecretStr 到日志。"""

        if self.workflow_checkpoint_database_url is not None:
            return self.workflow_checkpoint_database_url.get_secret_value()
        return self.database_url.replace("postgresql+asyncpg://", "postgresql://", 1)

    @property
    def default_llm_model(self) -> str:
        """根据当前 Provider 返回默认模型，供 Router 和 ChatService 共用。"""

        if self.llm_provider == "local_qwen":
            return self.local_qwen_model
        return self.openai_model


@lru_cache
def get_settings() -> Settings:
    """返回进程级缓存配置，避免每次请求重复解析环境变量。"""

    return Settings()
