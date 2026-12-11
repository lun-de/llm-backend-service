# Phase 12.1：现有系统架构分析报告

> 文档状态：现状审查基线  
> 审查日期：2026-11-27  
> 项目基线：Phase 1—Phase 11 已完成，最新数据库迁移为 `0009_memory_management`  
> 阶段边界：本阶段只检查和记录现有系统，不引入 LangGraph，不新增 Workflow 代码、数据库表或 API

## 1. 审查结论

当前项目已经是一套分层明确的异步 LLM 后端服务，具备普通聊天、结构化输出、Tool Calling、RAG、Agent Runtime、Planning、任务事件持久化以及 Agent Memory。现有模块已经提供 Phase 12 所需的大部分业务能力，LangGraph 后续应作为新的 Workflow 编排层接入，而不能替换或复制这些能力。

当前系统还不具备以下能力：

- 没有安装或引用 `langgraph`。
- 没有统一的 Graph Registry、Graph Builder、Node Registry 或 Workflow Engine。
- 没有 LangGraph Checkpointer，也没有 PostgreSQL Checkpoint 表。
- 没有独立的 Workflow Task、Workflow Execution、Workflow Approval、Workflow Event 模型。
- 没有 `interrupt()`、`Command(resume=...)` 或人工审批流程。
- Agent 的活动执行句柄、SSE 实时广播和取消仍是单进程能力。
- Agent State 虽然会保存到 PostgreSQL，但它是业务状态快照，不是可恢复的 Graph Checkpoint；当前明确禁止自动恢复。
- 系统没有可信 tenant 身份模型，只有 `user_id` 隔离，后续不能虚构多租户能力。

因此 Phase 12 的正确集成方式是：保留现有 API 和业务服务，在其上新增 Workflow 领域层，并通过 Adapter 调用现有 LLM、Tool、RAG、Memory 和 Agent Runtime。

## 2. 当前技术栈与运行形态

| 领域 | 当前实现 |
| --- | --- |
| 语言 | Python `>=3.12,<3.13` |
| Web | FastAPI、Pydantic v2、Uvicorn |
| 数据访问 | SQLAlchemy 2 Async、asyncpg、Alembic |
| 主数据库 | PostgreSQL 17 + pgvector |
| 缓存/限流 | Redis 7.4 |
| LLM | OpenAI Responses API 适配器、本地 Ollama Qwen 适配器 |
| 本地模型 | `qwen3:8b` |
| Embedding | Ollama `qwen3-embedding:0.6b`，固定 512 维 |
| 向量检索 | pgvector cosine + HNSW |
| 流式协议 | HTTP SSE |
| 测试 | pytest、pytest-asyncio、SQLite 内存集成测试、受控 Stub Provider |
| 部署 | Docker Compose：API、PostgreSQL、Redis；Ollama 位于宿主机 |

`pyproject.toml` 当前没有 LangGraph、LangChain 或 LangGraph PostgreSQL Checkpointer 依赖。

## 3. 应用装配与生命周期

应用入口位于 `app/main.py`，使用 `create_app()` 工厂完成以下装配：

1. 读取并校验集中配置 `Settings`。
2. 配置 JSON 日志。
3. 创建应用级 Embedding、Reranker、RAG Context Builder、RAG Prompt Builder。
4. 创建应用级 `AgentTaskManager`。
5. 注册 CORS、请求上下文、限流、并发和超时中间件。
6. 注册统一异常处理器。
7. 注册 `/api/v1` 下的现有业务路由。
8. 应用关闭时回收 Agent 后台任务、Redis 客户端和数据库连接池。

当前资源生命周期分为三类：

| 生命周期 | 代表对象 | 说明 |
| --- | --- | --- |
| 进程级 | SQLAlchemy Engine、Redis Client、LLM Provider、ModelRouter、ToolRegistry、AgentRuntime | 连接池、信号量、注册表和活动任务控制器需要共享 |
| 应用级 | EmbeddingService、Reranker、RAG Builder、MetricsRegistry、AgentTaskManager | 保存于 `app.state` |
| 请求级 | `AsyncSession`、业务 Service、Repository | 通过 FastAPI `Depends` 创建，不允许跨并发任务共享 |

需要注意：`create_app(settings=...)` 支持注入配置，但部分进程级工厂通过全局 `get_settings()` 装配。Phase 12 后续设计统一 Workflow 依赖容器时需要避免出现“应用配置”和“全局缓存配置”不一致的问题。

## 4. 当前逻辑架构

```mermaid
flowchart TB
    Client[HTTP / SSE Client] --> Middleware[Request Context / Rate Limit / Timeout]
    Middleware --> API[FastAPI API Layer]

    API --> Chat[Chat / Structured Service]
    API --> AgentService[Agent Service]
    API --> RAG[RAG Service]
    API --> Memory[Memory Service]
    API --> Document[Knowledge Base / Document Service]

    Chat --> Router[ModelRouter]
    AgentService --> AgentRuntime[Agent Runtime]
    AgentRuntime --> Router
    AgentRuntime --> Tools[Tool Registry + Executor]
    Tools --> RAG
    RAG --> Router
    RAG --> Embedding[Embedding Service]
    Memory --> Router
    Memory --> Embedding

    Chat --> Repositories[Repositories]
    AgentService --> Repositories
    RAG --> Repositories
    Memory --> Repositories
    Document --> Repositories
    Repositories --> PostgreSQL[(PostgreSQL + pgvector)]
    Middleware --> Redis[(Redis)]
    Router --> Provider[OpenAI / Local Qwen Provider]
    Embedding --> Ollama[Ollama Embedding]
```

项目遵循的主要依赖方向是：

```text
API Controller
  -> Application Service
    -> Domain Component / Adapter
      -> Repository / Provider
        -> PostgreSQL / Redis / Ollama / OpenAI
```

事务通常由 Service 或领域管理器负责提交和回滚，Repository 只完成数据访问。这个边界应被后续 Workflow Node Adapter 保留。

## 5. API 层现状

现有路由全部由 `app/main.py` 注册，主要能力如下：

| API 组 | 路径前缀 | 能力 |
| --- | --- | --- |
| Health | `/api/v1/health` | live、ready、PostgreSQL/Redis 健康检查 |
| Conversation | `/api/v1/conversations` | 创建、列表、详情、删除 |
| Chat | `/api/v1/chat` | 普通聊天、SSE、工具聊天、结构化输出 |
| Knowledge Base | `/api/v1/knowledge-bases` | 知识库 CRUD |
| Document | `/api/v1/.../documents` | 上传、解析、分块、Embedding、重处理、删除 |
| Retrieval | `/api/v1/retrieval/search` | 向量检索、过滤、可选 Rerank |
| RAG | `/api/v1/rag` | 无状态问答、SSE、评估 |
| Agent | `/api/v1/agents` | 同步运行、后台流式运行、任务、事件、取消 |
| Memory | `/api/v1/memories` | 提取、CRUD、混合检索、设置、审计、清理 |
| Tool | `/api/v1/tools` | 返回当前用户允许看到的工具定义 |
| Metrics | `/metrics` | Prometheus 文本格式指标 |

当前不存在 `/api/v1/workflows` 路由。

Controller 保持较薄，主要负责 HTTP Schema、认证依赖、Service 装配以及 SSE 编码；业务归属校验和事务通常位于 Service。

## 6. 身份、权限与隔离边界

当前身份由 `get_current_user_id` 提供：

- 非生产环境可从 `X-User-ID` 获取用户，也可使用 `dev_default_user_id`。
- 生产环境没有配置真实 IdP/JWT 验证时会明确拒绝请求，不把开发身份伪装成生产认证。
- Conversation、Knowledge Base、Document、Agent Task、Memory 的读取均带用户归属条件。
- 对“不存在”和“属于其他用户”的资源统一返回 404，降低 ID 枚举风险。
- Tool 执行同时经过部署白名单、任务允许列表和工具动态权限策略。
- 模型只能选择已注册工具并提供参数，不能提供可信 `user_id`、角色、任务 ID 或数据库连接。

当前没有 tenant ID、租户表或可信租户 Claim，因此 Phase 12 的现状基线只能承诺用户隔离。后续若任务要求多租户隔离，必须先明确身份来源和数据模型，不能仅增加一个客户端可传的 `tenant_id`。

## 7. LLM Provider 与模型管理

LLM 层已经完成 SDK 隔离：

```text
Business Service / Agent
  -> ModelRouter
    -> LLMProvider Protocol
      -> OpenAIProvider
      -> LocalQwenProvider（Ollama OpenAI-compatible API）
```

核心契约：

- `GenerationRequest`：统一输入、instructions、温度、输出上限、Tools 和结构化输出格式。
- `LLMResponse`：统一文本、Tool Calls、Provider 输出项、模型名和 Usage。
- `StreamEvent`：统一流式增量、完成、拒绝和错误事件。
- `ModelRouter`：按显式模型、场景路由和默认模型选择实际模型。
- 非流式调用只在可重试 Provider 错误、没有显式指定模型时允许 fallback。
- 流式调用一旦开始输出，不做透明重放或模型切换。
- Provider 内部管理超时、有限重试和并发信号量。

这是后续 Workflow 中所有 LLM Node 必须复用的边界。Graph Node 不应直接创建 OpenAI/Ollama Client。

## 8. Prompt 与 Structured Output

Prompt 当前按业务域管理，而不是一个全局 Prompt 数据库：

- Agent：`AgentPromptManager` 统一 ReAct 指令和安全约束，并有 Prompt 版本。
- Planning：`Planner` 使用独立的结构化计划指令和严格 Plan Schema。
- RAG：`RAGPromptBuilder` 将不可信文档置于 `<sources>` 边界并控制 Token Budget。
- Memory：Extraction 使用独立安全指令，只允许从用户消息提取候选记忆。
- Chat：使用集中配置中的默认 System Prompt，也允许请求提供 System Prompt。
- Structured Chat：使用 Pydantic JSON Schema 验证 `OrderAnalysis`，非法输出不会当作成功。

现有 Structured Output 能力可供后续 Workflow 业务节点复用，但当前没有跨域统一 Prompt Registry、数据库版本管理或 Prompt 发布系统。

## 9. Conversation 与上下文管理

Conversation History 由 `conversation` 和 `message` 表持久化。`ChatService` 的主要链路是：

```text
校验 Conversation 所有权
 -> 读取最近文本消息
 -> ContextService 按完整轮次和 Token Budget 裁剪
 -> 先提交用户消息
 -> 调用 ModelRouter
 -> 保存助手消息与 LLM Usage
```

重要边界：

- Conversation History 是用户对话记录。
- 它不是 Agent Working State。
- 它不是 Workflow State。
- 它不是长期 Memory。
- 普通 RAG 问答当前保持无状态，不自动写入 Conversation。

后续 Workflow 可以携带 `conversation_id` 引用会话，但不应把整个 Graph State 写进 `message` 表。

## 10. Agent Runtime 现状

### 10.1 组件职责

| 组件 | 当前职责 |
| --- | --- |
| `AgentRuntime` | 创建 Agent State、Execution Context、deadline，选择普通或 Planning Executor |
| `ExecutionController` | 当前进程内活动任务、总超时、取消令牌、状态快照持久化队列 |
| `AgentExecutor` | ReAct 模型/工具循环、步骤和工具次数限制、终态生成 |
| `PlanningAgentExecutor` | Planner、PlanExecutor、依赖/条件步骤、Replan 与工具步骤执行 |
| `AgentStateMachine` | Agent State 合法状态迁移和安全事件生成的唯一入口 |
| `AgentStatePersistenceService` | 将 Task 快照和新增事件提交 PostgreSQL |
| `AgentTaskManager` | 后台任务、SSE 订阅队列、事件广播、应用关闭回收 |
| `AgentMemoryHook` | 运行前检索记忆并注入上下文，运行后按设置提取候选记忆 |

### 10.2 运行链路

```mermaid
sequenceDiagram
    participant API as Agent API
    participant S as AgentService
    participant M as AgentMemoryHook
    participant R as AgentRuntime
    participant C as ExecutionController
    participant E as Agent/Planning Executor
    participant L as ModelRouter
    participant T as ToolExecutor
    participant DB as PostgreSQL

    API->>S: run / run-stream
    S->>M: before_run()
    M-->>S: Memory Context
    S->>R: run(context, config, state_sink)
    R->>C: execute under timeout/cancel token
    C->>E: execute loop
    loop bounded steps
        E->>L: generate
        alt tool calls
            E->>T: execute_many
            T-->>E: structured results
        else final answer
            E-->>C: terminal state
        end
        C->>DB: ordered state/event persistence
    end
    R-->>S: AgentResult
    S->>M: after_run()
    S-->>API: result / SSE events
```

### 10.3 并发与恢复边界

- `ExecutionController._active`、后台 Task 和订阅者 Queue 都在当前 Python 进程内。
- SSE 的慢订阅者不会阻塞执行；丢失的实时事件可通过 PostgreSQL 分页补查。
- 流式 Agent 使用独立后台 Task，客户端断开不会自动取消任务。
- 应用关闭会主动取消当前进程的 Agent 后台任务。
- 跨 Worker 实时广播、跨进程取消和任务抢占没有实现。
- `agent_task.state_payload` 保存的是业务快照；`resume_allowed` 默认且当前固定为 `false`。
- 服务重启后可以查询任务和事件，但不能从某个步骤安全恢复执行。

这些限制意味着 Phase 12 不能把现有 `AgentTask` 当作 LangGraph Checkpoint，也不能仅通过给现有状态表增加字段就宣称实现了恢复。

## 11. Tool Calling 现状

Tool Registry 是进程级单例，目前注册：

- `query_order_count`
- `query_order_amount`
- `query_reconciliation_status`
- `knowledge_search`

Tool Executor 的安全执行管线：

```text
部署/任务允许列表
 -> Registry 查找
 -> 动态权限策略
 -> JSON Object 解析
 -> Pydantic extra=forbid 参数校验
 -> 并发与调用数量限制
 -> 单工具 Timeout
 -> Handler 执行
 -> 敏感字段脱敏
 -> 结果大小限制
 -> 标准 ToolExecutionResult
```

工具不会执行模型生成的 Python、Shell 或 SQL。`knowledge_search` 通过生产 Gateway 复用现有 Retrieval Service，并使用可信用户上下文校验知识库所有权。

并发规则已经考虑副作用和 `concurrency_safe` 元数据，但 SQLAlchemy `AsyncSession` 仍不能被多个并行 Node 共享。未来 Workflow Fan-out 必须为数据库型 Node 创建独立 Session，或明确串行执行。

## 12. RAG 系统现状

RAG 已形成完整链路：

```text
文件上传
 -> 文件类型/大小/UTF-8 校验
 -> Markdown/TXT/PDF Parser
 -> Chunk Strategy
 -> qwen3-embedding:0.6b / 512 dimensions
 -> PostgreSQL pgvector
 -> cosine Top-K + metadata filters
 -> optional Rerank
 -> deduplicate + Token Budget Context
 -> Qwen generation
 -> citation validation
```

主要可复用组件：

- `DocumentIngestionService`
- `RetrievalService`
- `PgVectorStore`
- `EmbeddingService`
- `RAGContextBuilder`
- `RAGPromptBuilder`
- `RAGService`
- `KnowledgeSearchTool`

当前 Rerank Provider 只允许 `none`。未配置真实 Rerank 服务时会明确跳过，不会用 Mock 冒充生产排序。

RAG 数据按 Knowledge Base owner 隔离，过滤条件进入检索链路。Phase 12 的 RAG Node 应调用 Service/Adapter，不能直接访问 `document_chunk` 或自行拼 pgvector SQL。

## 13. Memory 系统现状

当前系统严格区分四类状态：

| 状态 | 当前载体 | 用途 |
| --- | --- | --- |
| Conversation History | `conversation`、`message` | 用户与助手对话事实记录 |
| Agent State | `agent_task`、`agent_execution_event` | 单次 Agent 执行过程与审计 |
| Session Memory | `memory_record`，`scope=session` | 与当前 Conversation 绑定的短期记忆 |
| User Memory | `memory_record`，`scope=user` | 跨会话长期记忆 |

自动记忆链路：

```text
Agent before_run
 -> hybrid Memory Retrieval
 -> Memory Context Builder
 -> 作为不可信 system context 注入 Agent

Agent after_run
 -> Memory Extractor（LLM 只产候选）
 -> Memory Classifier（确定性规则）
 -> Memory Manager
 -> INSERT / MERGE / SUPERSEDE / REJECT
```

Memory 具备：

- `episodic / semantic / preference / procedural` 类型。
- `session / user` Scope。
- `active / superseded / expired / deleted` 生命周期。
- 精确去重、语义去重、冲突检测和用户确认语义。
- 关键词、语义、Hybrid 检索和加权排序。
- 敏感信息阻断、用户设置、版本控制、审计事件。
- Embedding 不可用时 Hybrid 明确降级；Semantic 模式明确失败。

Phase 12 的 Memory Node 应复用 `MemoryRetriever`、`MemoryContextBuilder`、`MemoryManager` 或现有 Hook Adapter，不应把 Memory 字段并入一个巨大的 Workflow State。

## 14. 数据库现状

迁移链：

```text
0001_initial
 -> 0002_rag_documents
 -> 0003_rag_constraints
 -> 0004_document_chunks
 -> 0005_pgvector_embeddings
 -> 0006_agent_state
 -> 0007_agent_api
 -> 0008_memory_core
 -> 0009_memory_management
```

现有主要表：

| 表 | 领域职责 |
| --- | --- |
| `conversation` | 会话归属和标题 |
| `message` | 用户/助手/工具消息 |
| `llm_request_log` | 模型 Usage、延时、状态和错误摘要 |
| `knowledge_base` | 知识库配置和 owner |
| `document` | 原始文档及处理状态 |
| `document_chunk` | 文档 Chunk、元数据和 512 维向量 |
| `agent_task` | Agent 业务任务和最新安全 State 快照 |
| `agent_execution_event` | Agent 追加式执行事件 |
| `memory_record` | Session/User Memory 主记录、全文索引和向量 |
| `memory_audit_event` | Memory 追加式审计 |
| `memory_user_setting` | 用户 Memory 开关和预算 |

当前没有 Workflow、Execution、Approval、Workflow Event 或 LangGraph Checkpoint 表。

## 15. Redis 与后台执行现状

Redis 当前用于 HTTP 限流和健康检查基础设施，不是以下能力的事实来源：

- Agent/Workflow 任务队列。
- 跨进程事件总线。
- 分布式锁。
- LangGraph Checkpoint。
- Workflow 调度或 Worker 租约。

当前 Agent 流式任务通过 `asyncio.create_task()` 运行在 API 进程。它适合现有有限时 Agent，但不能直接承诺长时间 Workflow 在滚动发布、进程崩溃或多 Worker 环境中的可靠执行。

## 16. 可观测性现状

已有能力：

- 中间件生成/透传 request ID。
- JSON 结构化日志。
- HTTP 请求数、耗时、拒绝原因和并发指标。
- Agent 完成状态/耗时指标。
- RAG、Retrieval、Memory 提取/检索/写入指标。
- `llm_request_log` 持久化模型 Usage、延时和失败摘要。
- Agent Event 保存安全摘要，不持久化隐藏思维链。
- SSE 事件具有任务内 sequence，可从数据库补查。

当前没有 OpenTelemetry Span、分布式 Trace Backend 或统一的 Node Execution Trace。日志中也还没有 Phase 12 要求的 `workflow_id`、`execution_id`、`node_execution_id`、`parent_execution_id`。

后续应复用现有日志和 Metrics 基础设施扩展字段，避免重新建设另一套互不关联的观测系统。

## 17. 错误、超时与可靠性现状

已有的可靠性控制：

- HTTP 请求总超时、最大并发和 Redis 限流。
- LLM/Embedding Provider 的有限重试、指数退避、超时和并发限制。
- Tool 单调用超时、批量上限、并发上限、结果大小限制和结构化错误。
- Agent 总超时、步骤上限、Tool Call 上限、Plan/Replan 上限和主动取消。
- 数据访问显式 commit/rollback。
- Agent 状态快照和事件按序持久化。
- RAG 无真实 Rerank 时明确跳过。
- Memory 提取失败不破坏已成功的 Agent 主结果。

当前缺口：

- 没有通用 Node RetryPolicy 和节点级 Timeout/Fallback 契约。
- 没有 Workflow 级幂等键或外部副作用提交记录。
- 没有失败节点的 Checkpoint 恢复。
- 没有死信、待人工处理任务或 Worker Lease。
- 没有服务重启后的自动恢复执行。
- 没有人工审批和重复审批防护。

## 18. 测试体系与兼容性基线

测试采用单元测试与集成测试分层：

- 单元测试覆盖 Provider、Model Router、Context、Tool、Agent State/Runtime/Planning、RAG、Memory 等核心组件。
- 集成测试覆盖 Chat、Tool、RAG、Agent API、Agent 持久化、Memory API、Repository 和中间件。
- 数据库测试使用每用例独立的 SQLite 内存数据库。
- Embedding 测试使用明确的 512 维 `StubEmbeddingProvider`，不会冒充生产 Provider。
- 真实 PostgreSQL 的 pgvector DDL 和 HNSW 行为主要由迁移及 Docker 环境承担，SQLite 测试不能完全覆盖生产数据库语义。

2026-11-27 执行完整回归：

```text
331 passed in 3.53s
```

该结果是 Phase 12 后续每个工程迭代必须保持的最低回归基线。新增 Workflow 测试还需要补充 PostgreSQL Checkpointer、服务重启恢复、并行 State Reducer、HITL 和 SSE 重连等当前测试不存在的场景。

## 19. Phase 12 可复用能力清单

| Phase 12 需求 | 当前可复用实现 | 复用方式 |
| --- | --- | --- |
| LLM Node | `ModelRouter`、`LLMProvider` | 新增 Adapter，Node 不接触 SDK |
| Agent Node/Subgraph | `AgentRuntime`、`AgentService` | Adapter 调用，保留现有状态机和限制 |
| Tool Node | `ToolRegistry`、`ToolExecutor` | 注入可信 Context，复用权限和结果契约 |
| RAG Node | `RetrievalService`、`RAGService` | 请求级 Session Adapter |
| Memory Node | `MemoryRetriever`、`MemoryManager`、Hook | 复用检索/写入策略，不复制 Memory State |
| Conversation Context | `ConversationService`、`ContextService` | 只读取/引用会话，不混入 Graph Checkpoint |
| Structured Output | Pydantic Schema + Provider text format | 复用严格校验模式 |
| Persistence | SQLAlchemy Async、Repository、Alembic | 新增独立 Workflow Repository/迁移 |
| Streaming | 现有 SSE 编码和事件分页思想 | 新建 Workflow Event 契约，不能依赖连接生命周期 |
| Observability | JSON Logging、MetricsRegistry、request ID | 扩展 Workflow/Node 低基数字段 |
| Security | `user_id` 依赖、资源归属、工具权限 | 所有 Workflow 查询和操作强制用户过滤 |

## 20. 不能直接复用或混用的对象

以下概念必须保持独立：

| 概念 | 不能替代它的现有对象 | 原因 |
| --- | --- | --- |
| Workflow State | Conversation Message | 对话历史不是可变执行状态 |
| Workflow State | Agent State | Agent 只是 Workflow 中一种可调用能力 |
| LangGraph Checkpoint | `agent_task.state_payload` | 后者没有 channel/version/pending writes 等恢复语义 |
| Workflow Task | LangGraph Checkpoint | 业务完成状态不能通过“存在 checkpoint”推断 |
| Workflow Event | Agent Event | 事件类型、节点层级和生命周期不同 |
| Workflow Approval | Memory Audit / Agent Event | 审批需要独立状态、权限、版本和幂等约束 |
| Long-term Memory | Workflow State | 生命周期和用户控制完全不同 |
| Tenant Identity | `X-User-ID` | 当前没有可信租户模型 |

## 21. 后续设计必须解决的架构问题

本节只记录从现状发现的问题，不在 Phase 12.1 提前给出最终方案：

1. Graph 如何以进程级编译实例复用，同时为每次执行注入请求级 Service/Session。
2. LangGraph State、业务 Workflow Task 和 Checkpoint 的字段与事务边界如何分离。
3. PostgreSQL Checkpointer 是复用现有 Engine，还是使用官方要求的独立连接池。
4. API 进程内后台 Task 是否足以承载目标 Workflow；若不足，Worker 和任务租约如何设计。
5. SSE 多订阅者、断线重连和历史事件补偿如何与数据库 Event Store 协同。
6. Human-in-the-Loop 恢复时如何避免 interrupt 前 Node 的外部副作用重复发生。
7. Fan-out Node 如何保证每个并行数据库任务使用独立 `AsyncSession`。
8. `Command`、`Send` 和 Reducer 并发更新怎样约束 State 冲突。
9. 如何定义 Node 级错误分类、RetryPolicy、Timeout、Fallback 和最终失败语义。
10. 如何保持现有 `/chat`、`/rag`、`/agents` 和 `/memories` API 完全兼容。
11. 缺少 tenant 身份时，Phase 12 V1 的隔离承诺应如何明确限定为 user scope。
12. 现有全局缓存工厂与 `app.state` 依赖如何统一，避免测试和部署配置漂移。

## 22. 本阶段验收结论

Phase 12 第一项要求已经完成：已检查当前目录、技术架构、LLM Provider、模型路由、Prompt、Agent Loop、Planning、Tool Calling、Tool Registry、RAG、Memory、Conversation、上下文、Structured Output、日志指标、FastAPI 路由、数据库模型、配置、部署和测试体系。

本阶段没有：

- 修改任何现有业务代码。
- 安装 LangGraph。
- 新增数据库迁移。
- 注册 Workflow API。
- 改变 Docker Compose。

下一步应按总指令进入 Phase 12 第二步：基于本报告输出目标架构、模块依赖关系、数据库变更方案和 API 设计方案。该步骤仍然是设计阶段，需要用户确认后才能开始编码。
