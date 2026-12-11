# LLM Backend Service — Phase 1 架构设计

> 状态：待确认；本阶段只包含需求、架构和实施设计，不包含业务代码。
>
> 环境基线：macOS arm64，宿主机 Python 3.12.12。项目与 Docker 镜像统一使用 Python 3.12。
>
> Docker 环境：Docker CLI 29.9.3、Compose 5.7.0、Colima Docker Engine 29.5.2（Linux arm64）已安装并验证连接成功。Docker Desktop 官方下载源连接重置，因此采用等价的开源 Colima Engine。

## 1. 目标与边界

第一版提供统一 LLM Provider、持久化多轮会话、SSE、受控 Function Calling、Structured Output、Token 统计和基础工程治理。它是未来 RAG、Agent、Memory、MCP 的底座，但本期不实现这些能力，也不引入 LangChain/LangGraph。

明确边界：

- Conversation History 只保存会话事实，不承担长期记忆提取和召回。
- Provider 只适配模型 API；上下文、工具循环和持久化属于 Service 层。
- 模型只能选择 Registry 中已注册且获授权的工具，不能执行任意代码或 SQL。
- 当前身份通过开发专用 `X-User-ID` 请求头注入；生产部署必须替换为真实认证中间件。
- PostgreSQL 是业务事实来源；Redis 只用于限流、短期状态和并发辅助，不存放必须持久化的会话事实。

## 2. 需求冲突与技术决策

### 2.1 Python 版本

原要求为 Python 3.11+，本机为 3.12.12，两者兼容。`pyproject.toml` 将声明 `>=3.12,<3.13`，Docker 基础镜像固定为 `python:3.12.12-slim`，防止补丁版本随镜像标签漂移。

### 2.2 “统一响应”与 SSE

普通 JSON API 使用统一 envelope；SSE 不能再包一层普通 JSON 响应，否则会破坏增量协议。SSE 每个事件的 `data` 字段使用统一 JSON 结构，是唯一例外。

### 2.3 Token 限制与精确计数

不同模型 tokenizer 不同。请求前的上下文裁剪采用可插拔估算器，只用于预算保护；请求后的计费与统计以 OpenAI Usage 为准，不把估算值当成账单值。

### 2.4 Responses API 与工具循环

工具调用输出必须用原始 `call_id` 关联，并以 `function_call_output` 返回模型。Tool Service 驱动有限循环；Provider 只负责协议转换。限制总轮数、单轮调用数、超时与白名单，防止失控循环。

### 2.5 流式持久化

用户消息在模型调用前事务性保存；助手消息仅在完整结束后保存。客户端断开时取消上游流，不保存不完整助手消息，并记录取消状态。这样历史中不会混入看似完整的半截回答。

### 2.6 API Key 缺失时的可启动性

服务、PostgreSQL、Redis 和迁移在没有 OpenAI Key 时仍可启动并通过基础健康检查；调用 LLM 接口时返回明确的配置错误。测试全部使用 Fake/Mock Provider，不依赖真实密钥。

## 3. 系统架构

```mermaid
flowchart LR
    Client[API Client] --> MW[Request ID / Logging / CORS / Error Middleware]
    MW --> API[FastAPI v1 Controllers]
    API --> CS[Chat & Conversation Services]
    API --> HS[Health Service]
    CS --> CTX[Context Service]
    CS --> TS[Tool Service]
    CS --> TM[Token Manager]
    CS --> MR[Model Router]
    MR --> P[LLM Provider Interface]
    P --> OAI[OpenAI Responses Provider]
    TS --> REG[Tool Registry + Policy]
    REG --> BT[Business Tools]
    CS --> REPO[Repositories]
    TM --> REPO
    REPO --> PG[(PostgreSQL)]
    MW --> RL[Redis Rate Limiter]
    HS --> PG
    HS --> REDIS[(Redis)]
    RL --> REDIS
```

依赖方向固定为 `API -> Service -> Repository/Provider/Tool abstraction -> Infrastructure`。下层模块不能反向导入 Controller；模型和数据库对象不直接泄漏到 API schema。

## 4. 模块职责

| 模块 | 职责 | 不负责 |
|---|---|---|
| API | HTTP/SSE 协议、参数校验、状态码、依赖注入 | 数据库查询、工具循环 |
| Core | 配置、日志脱敏、异常、请求 ID、中间件、安全策略 | 业务规则 |
| Services | 业务编排、事务边界、所有权校验、上下文与工具循环 | 第三方 SDK 细节 |
| LLM Provider | Responses API 普通/流式/工具/结构化协议适配、错误归一化 | 会话持久化 |
| Model Router | 按场景选择主/备模型，提供降级策略接口 | 智能路由算法 |
| Context Service | System Prompt 注入、最近 N 轮、Token Budget、截断策略 | 长期 Memory |
| Tool Registry | 注册/注销/发现、JSON Schema、白名单和权限元数据 | 调用 LLM |
| Tool Executor | Pydantic 参数验证、超时、并发与错误封装 | 任意代码/SQL 执行 |
| Repositories | SQLAlchemy Async CRUD、查询与锁定 | 业务编排 |
| Token Manager | Usage 记录与用户/会话聚合、成本接口 | 假设计费规则 |
| Infrastructure | PostgreSQL、Redis、OpenAI SDK、生命周期管理 | HTTP 表现层 |

Provider 使用协议化返回对象 `LLMResponse/LLMChunk/ToolCall/TokenUsage`，避免 Service 依赖 OpenAI SDK 的具体类型。Provider 异常统一映射为可重试、不可重试、限流、认证、超时和内容拒绝等领域异常。

## 5. 核心时序

### 5.1 普通对话

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant S as ChatService
    participant R as Repositories
    participant X as ContextService
    participant P as Provider
    C->>A: POST /chat + X-User-ID
    A->>S: send_message
    S->>R: 校验 conversation.user_id
    S->>R: 保存 user message
    S->>X: 组装并裁剪上下文
    X->>R: 批量读取最近消息
    S->>P: generate
    P-->>S: text + usage + request_id
    S->>R: 同一事务保存 assistant + request log
    S-->>A: ChatResponse
    A-->>C: response envelope
```

### 5.2 Function Calling

```mermaid
sequenceDiagram
    participant S as ToolService
    participant P as Provider
    participant R as ToolRegistry
    participant E as ToolExecutor
    S->>P: input + allowed tool schemas
    P-->>S: function_call(name,args,call_id)[]
    loop 每个调用（受并发和总次数限制）
        S->>R: resolve + permission check
        R-->>S: ToolDefinition
        S->>E: validate + execute(timeout)
        E-->>S: ToolResult
    end
    S->>P: function_call_output(call_id, result)[]
    P-->>S: final text 或下一批 function_call
```

### 5.3 SSE 协议

每个事件严格为：

```text
event: content_delta
data: {"request_id":"...","conversation_id":"...","message_id":"...","data":{"delta":"..."}}

```

事件顺序为 `message_start -> content_delta* -> message_end`；异常为 `error` 后结束。`message_end` 携带 usage 和最终消息 ID。服务每隔可配置时间发送 SSE comment heartbeat，反向代理关闭缓冲。

## 6. 数据库设计

使用 PostgreSQL UUID 主键、UTC `TIMESTAMPTZ`、数据库级外键和必要索引。`message.content` 使用 `JSONB`：文本消息存为 `{"text":"..."}`，未来可安全扩展 tool call/result 等内容块。

```mermaid
erDiagram
    CONVERSATION ||--o{ MESSAGE : contains
    CONVERSATION ||--o{ LLM_REQUEST_LOG : produces
    CONVERSATION {
        uuid id PK
        varchar user_id
        varchar title
        timestamptz created_at
        timestamptz updated_at
    }
    MESSAGE {
        uuid id PK
        uuid conversation_id FK
        varchar role
        jsonb content
        varchar message_type
        integer token_count
        timestamptz created_at
    }
    LLM_REQUEST_LOG {
        uuid id PK
        varchar request_id UK
        uuid conversation_id FK
        varchar user_id
        varchar model
        integer input_tokens
        integer output_tokens
        integer total_tokens
        integer latency_ms
        varchar status
        text error_message
        timestamptz created_at
    }
```

索引规划：

- `conversation(user_id, updated_at DESC)`：用户会话列表。
- `message(conversation_id, created_at, id)`：稳定顺序读取历史，避免 N+1。
- `llm_request_log(conversation_id, created_at)` 与 `(user_id, created_at)`：会话/用户统计。
- `llm_request_log(request_id)` 唯一索引：请求追踪与幂等记录定位。
- 删除 conversation 时 messages 级联删除；request log 保留审计价值，外键使用 `SET NULL`，因此其 `conversation_id` 可空。

事务边界由 Service 通过 Unit-of-Work 风格的 AsyncSession 控制，Repository 不自行提交。数据库瞬时错误仅对明确幂等操作重试，禁止盲目重放可能已落库的写操作。

## 7. API 设计

开发身份头：`X-User-ID`，本地默认值只允许在 `APP_ENV=development|test` 使用；生产环境缺失直接拒绝。

普通成功响应：

```json
{"request_id":"uuid","data":{},"meta":{}}
```

普通错误响应：

```json
{"request_id":"uuid","error":{"code":"CONVERSATION_NOT_FOUND","message":"...","details":{}}}
```

| Method | Path | 输入/行为 | 成功状态 |
|---|---|---|---|
| POST | `/api/v1/conversations` | `title?`，创建当前用户会话 | 201 |
| GET | `/api/v1/conversations` | `limit,cursor`，只返回当前用户 | 200 |
| GET | `/api/v1/conversations/{id}` | 会话详情与分页消息 | 200 |
| DELETE | `/api/v1/conversations/{id}` | 所有权校验后删除 | 204 |
| POST | `/api/v1/chat` | `conversation_id,message,model?,system_prompt?` | 200 |
| POST | `/api/v1/chat/stream` | 同普通对话，返回 `text/event-stream` | 200 |
| POST | `/api/v1/chat/tool` | 加 `allowed_tools?`，执行受控工具循环 | 200 |
| POST | `/api/v1/chat/structured` | 生成并校验 `OrderAnalysis` | 200 |
| GET | `/api/v1/tools` | 当前用户可见工具及 schema | 200 |
| GET | `/api/v1/health/live` | 进程存活，不探测外部依赖 | 200 |
| GET | `/api/v1/health/ready` | PostgreSQL、Redis、迁移状态 | 200/503 |
| GET | `/api/v1/health` | 兼容入口，返回综合状态 | 200/503 |

主要状态码：400 业务输入错误，401 缺少生产身份，403 所有权/工具权限，404 会话不存在，409 状态冲突，422 Pydantic 校验，429 限流，502 上游不可用，503 未就绪，504 超时。

`OrderAnalysis` 使用 `Decimal` 金额、`Literal["low","medium","high"]` 风险枚举和严格 JSON Schema。拒绝、不完整、解析失败分别映射为不同领域错误，便于调用方处理。

## 8. 工具设计

`ToolDefinition` 包含 name、description、Pydantic 参数模型、异步 handler、timeout、required_permissions 和 enabled。Registry 启动时注册：

- `query_order_count(date: date) -> {date, order_count}`
- `query_order_amount(date: date) -> {date, total_amount, currency}`
- `query_reconciliation_status(date: date) -> {date, status, completed_at?}`

模拟数据由业务工具内部的确定性数据源实现，模型无权构造结果。未知日期返回定义明确的“无数据”结果，不伪装成工具失败。参数验证、权限失败、超时和 handler 异常均序列化为安全的 tool output；内部堆栈只写脱敏日志。

默认限制：最多 5 个模型工具轮次、总计 10 次调用、单工具 5 秒、并行上限 4；都可通过环境变量调整并设安全上限。

## 9. 工程治理

- 配置：`pydantic-settings`，环境变量前缀清晰，Secret 不进入 repr/log。
- 日志：JSON 结构化日志，注入 request/user/conversation ID；API Key、Authorization、Cookie 和常见 PII 字段脱敏。
- 超时：HTTP 层总超时、Provider 超时、工具超时分别配置；SSE 不使用普通总响应超时。
- 重试：Provider 对 408/429/5xx 和连接错误做带抖动指数退避；认证、校验、内容拒绝不重试。
- 并发：进程内 `asyncio.Semaphore` 限制 LLM 并发，Redis 令牌桶/滑动窗口实施多实例限流。
- 健康：liveness 与 readiness 分离，readiness 不调用 OpenAI，避免外部供应商故障导致容器重启风暴。
- 安全：CORS 默认仅本地 origin；限制消息体大小；不记录完整 prompt/tool result；容器使用非 root 用户。
- 可观测性：请求 ID、上游 request ID、latency、usage、状态持久化；预留 metrics adapter，不在本期引入重型监控栈。

## 10. 项目目录

```text
llm-backend-service/
├── app/
│   ├── api/{dependencies.py,response.py,v1/}
│   ├── core/{config.py,exceptions.py,logging.py,middleware.py,security.py}
│   ├── db/{base.py,session.py,redis.py}
│   ├── llm/{base.py,types.py,openai_provider.py,model_router.py,token_manager.py}
│   ├── models/{conversation.py,message.py,llm_request_log.py}
│   ├── repositories/{conversation.py,message.py,llm_log.py}
│   ├── schemas/{common.py,chat.py,conversation.py,analysis.py}
│   ├── services/{chat.py,context.py,conversation.py,tool.py,health.py}
│   ├── tools/{registry.py,executor.py,business/}
│   └── main.py
├── migrations/versions/
├── tests/{unit,integration}/
├── docker/entrypoint.sh
├── docs/
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
├── alembic.ini
├── .env.example
└── README.md
```

相较建议目录的调整：增加 `llm/types.py` 隔离 SDK 类型；增加 `api/dependencies.py` 集中依赖注入；增加 Redis 生命周期模块；使用 `pyproject.toml` 作为依赖和工具的单一配置源，必要时导出锁定依赖供镜像构建。

## 11. Docker 本地部署设计

Compose 包含 `api`、`postgres`、`redis` 三个服务和命名卷。PostgreSQL/Redis 先通过健康检查，API entrypoint 再执行 `alembic upgrade head`，成功后启动 Uvicorn。API 自身暴露 `/api/v1/health/ready` 健康检查。

预期使用方式：

```bash
cp .env.example .env
# 在 .env 中设置 OPENAI_API_KEY（仅真实 LLM 调用需要）
docker compose up --build
```

Redis 和 PostgreSQL 均由 Compose 镜像提供，无需宿主机单独安装服务。开发 Compose 可以挂载源码并启用 reload；默认 Compose 使用接近生产的不可变镜像、非 root 用户和持久卷。

## 12. 测试策略与验收

- 单元测试：Fake Provider、Registry/Executor、Context 截断、Model Router、Token Manager、异常映射。
- Repository 集成测试：独立 PostgreSQL 测试库，事务回滚或每例清理；验证级联、索引查询语义和用户隔离。
- API 集成测试：`httpx.AsyncClient` + ASGI transport，覆盖 CRUD、普通/工具/结构化/SSE、错误 envelope。
- Function Calling：脚本化 Fake Provider 先返回单/多 tool calls，再检查 `call_id` 对应结果并返回最终文本。
- SSE：验证事件顺序、合法 JSON、错误事件、取消时不保存半截回复。
- 超时/重试：使用可控时钟或短超时 Fake，确认只重试可重试错误。
- 覆盖率：核心模块 line coverage >=80%，同时保留关键异常分支测试。
- Docker 验收：全新卷启动、迁移、三个 healthcheck、API CRUD、重启持久化、容器日志无 secret。

## 13. 分阶段实施计划

1. **Phase 2 基础工程**：配置、日志、异常、中间件、DB/Redis、模型与首个迁移、Compose、健康检查；运行基础与容器测试。
2. **Phase 3 Provider**：抽象类型、OpenAI Responses 普通/流式适配、错误分类、Usage、Router；使用 Mock SDK 测试。
3. **Phase 4 Chat/Context**：Repository、会话 CRUD、上下文策略、普通与 SSE 对话、所有权隔离；运行 DB/API 测试。
4. **Phase 5 Function Calling**：Registry、Executor、三个业务工具、有限工具循环、权限；运行完整链路测试。
5. **Phase 6 Structured Output**：OrderAnalysis 严格 schema、解析与拒绝/不完整处理；运行 schema 测试。
6. **Phase 7 工程化**：Redis 限流、并发、重试、超时、日志脱敏和可观测性收尾；运行异常测试。
7. **Phase 8 验收**：全量测试和覆盖率、全新 Docker 构建/迁移/启动、README 从零复现。

每个阶段完成后提交：实现摘要、核心原理、关键设计、替代方案、实际测试结果、已知问题，并等待确认后继续。

## 14. Phase 1 验收结论与待确认项

架构可覆盖需求，未发现阻断性冲突。建议确认以下默认决策后进入 Phase 2：

1. 采用 Python 3.12.12 / Docker Python 3.12。
2. 开发身份使用 `X-User-ID`，生产模式禁止默认用户。
3. 消息内容采用 JSONB；Token 日志冗余 `user_id` 以支持删除会话后仍可审计统计。
4. 无 OpenAI Key 时允许基础服务启动，但 LLM 接口明确失败。
5. Redis/PostgreSQL 由 Compose 管理，不依赖宿主机安装版本。
