# Phase 11.1：Agent Memory 架构审查与方案设计

> 文档状态：架构评审稿  
> 阶段边界：本阶段只做真实代码审查和方案设计，不实现 Memory 业务代码，不创建数据库表，不生成 Alembic 迁移。  
> 设计基线：Phase 10.12 完成后的代码，数据库迁移版本为 `0007_agent_api`。

## 1. 本阶段结论

当前项目已经具备构建 Memory V1 所需的大部分基础设施：异步 FastAPI、请求级 SQLAlchemy Session、PostgreSQL/pgvector、Redis、512 维本地 Qwen Embedding、统一 LLM Provider、Agent Runtime、状态持久化、用户归属过滤和自动化测试框架。但项目中**尚不存在 Memory 模型、存储、提取、分类、检索、生命周期或 Agent 集成代码**。

Phase 11 必须继续保持以下四种数据边界，不能复用同一张表或同一个领域对象：

| 类型 | 当前载体 | 生命周期 | 是否跨会话 | Phase 11 处理方式 |
| --- | --- | --- | --- | --- |
| Conversation History | `conversation`、`message` | 用户会话长期保存 | 否 | 保持不变，只作为候选记忆的来源之一 |
| Agent State | `agent_task`、`agent_execution_event` | 单次任务执行与审计 | 否 | 保持不变，不写入 Memory 表 |
| Short-term Memory | 当前未实现 | 分钟/小时级 TTL | 通常否 | Redis 独立命名空间，按用户和会话/任务隔离 |
| Long-term Memory | 当前未实现 | 跨会话，直到过期/删除 | 是 | PostgreSQL 独立表 + pgvector + 全文索引 |

关键决策：

1. 长期记忆使用 PostgreSQL，语义向量使用 pgvector `vector(512)`。
2. 复用现有 `EmbeddingService` 和 `qwen3-embedding:0.6b`，不创建第二套 Embedding 协议。
3. 短期记忆使用 Redis TTL，但 Redis 不是长期事实来源。
4. Memory 检索采用关键词、向量和结构化过滤的混合检索；`user_id` 权限条件必须进入 SQL。
5. LLM 只能生成候选记忆，候选必须经过规则校验、敏感信息策略、分类和阈值后才能保存。
6. Memory 以不可信上下文注入模型，绝不能覆盖 System Prompt、工具权限或 Agent 控制指令。
7. 通过 Agent Service/Memory Orchestrator 的前置、后置 Hook 集成，避免污染 Agent Runtime 核心循环。

## 2. 当前项目真实架构审查

### 2.1 已实现能力

| 层次 | 真实实现 | Memory 可复用点 |
| --- | --- | --- |
| API | FastAPI 路由、Pydantic Schema、统一成功响应和异常处理 | 延续 `/api/v1/memories` 风格和依赖注入 |
| 身份 | 非生产环境从 `X-User-ID` 获取用户；生产环境主动报 `AUTH_NOT_CONFIGURED` | V1 所有 Memory API 只信任认证上下文的 `user_id` |
| 数据库 | SQLAlchemy 2 异步 Engine、请求级 `AsyncSession`、Alembic | 新建独立 Repository，事务由 Service 管理 |
| Redis | 进程级异步客户端，已有超时和关闭逻辑 | 保存有 TTL 的短期记忆和可选防重锁 |
| Conversation | `Conversation`/`Message` 持久化，会话按 `user_id` 过滤 | 作为提取来源；不改造成 Memory |
| Chat | `ChatService` 保存消息、构建最近轮次上下文、调用模型、记录 Usage | 后续可在聊天成功后触发候选提取，但不能阻塞主回答 |
| Context | `ContextService` 按完整轮次和 Token Budget 选择最近消息 | 复用 Token 估算思想；Memory 使用独立 Context Builder |
| LLM | Provider 无关的 `GenerationRequest`/`LLMResponse` 和 `ModelRouter` | 提取/冲突判断可使用受约束的结构化输出 |
| Embedding | 批量异步 Embedding、数量/维度/有限值校验 | 长期记忆入库和查询均复用，固定 512 维 |
| RAG | pgvector cosine 召回、白名单过滤、Top-K、Rerank 契约 | 复用算法和 Provider，不复用知识库数据模型 |
| Agent Core | 不可变 `AgentState`、`AgentContext`、状态机和结构化事件 | Memory Context 只在任务创建前装入；不写进执行事件 |
| Agent Runtime | Runtime/Executor/Controller 分层、总超时、取消和状态 Sink | Runtime 保持无存储依赖，集成放在 Service 外层 |
| Agent Persistence | `agent_task` 快照和 append-only 事件，按用户隔离 | 可借鉴乐观状态、防越权和审计方式 |
| 测试 | SQLite 单元/集成测试、PostgreSQL/pgvector Docker 验收 | Memory SQL 特性需额外 PostgreSQL 集成测试 |

### 2.2 真实调用边界

- `ChatService` 会从 `message` 加载最近会话历史，并由 `ContextService` 装入上下文；这只是 Conversation History，不是短期或长期 Memory。
- `AgentService._build()` 对 `conversation_id` 只做当前用户归属校验。当前 `conversation_history` 实际只可能包含知识库 ID 的可信控制消息，并不会加载 `message` 表。
- `AgentRuntime.run()` 只接收已经准备好的 `AgentContext`，负责创建单次 `AgentState`、deadline 并选择 Executor。
- `AgentState` 中的 messages、tool results 和 events 都属于一次任务，不可升级成用户长期记忆。
- RAG 的 `PgVectorStore` 只用 `knowledge_base_id` 检索文档 Chunk。Memory 需要不同字段、权限、生命周期和更新语义，因此只能复用模式，不能复用 `document_chunk` 表。

### 2.3 当前缺失能力

1. 没有 Memory 领域类型、状态机和配置。
2. 没有候选提取、分类、敏感信息检测或保存策略。
3. 没有长期 Memory 表、全文索引、向量索引和审计表。
4. 没有 Redis 短期记忆协议、TTL 续期和清理策略。
5. 没有去重、冲突处理、版本更新、过期和用户删除能力。
6. 没有混合检索、Memory Top-K 或 Context Token Budget。
7. 没有 Memory 管理 API、设置 API 和可观测指标。
8. 没有生产认证和 tenant 模型。当前不能宣称具备生产级租户隔离。
9. Agent 尚未读取 Conversation History，也没有 Memory 前置/后置 Hook。
10. 当前任务事件的实时广播仍是单进程内存能力，不能被当作 Memory 事件总线。

### 2.4 不应直接复用的模块

| 现有模块 | 不直接复用的原因 | 正确做法 |
| --- | --- | --- |
| `message` 表 | 保存原始对话，不具备重要性、置信度、过期、冲突或向量字段 | 只记录来源 ID，Memory 独立持久化 |
| `agent_task.state_payload` | 单任务快照，终态不可变，恢复默认关闭 | Memory 使用独立可版本化模型 |
| `document_chunk` | 面向知识库文档，权限从 Knowledge Base 继承 | 新建带 `user_id` 的 Memory 查询模型 |
| `ContextService` | 只认识聊天 Message 和完整轮次 | 新建 `MemoryContextBuilder`，共享 TokenEstimator 即可 |
| Agent execution events | 面向执行调试且为 append-only | Memory 使用独立审计事件，避免语义混杂 |

## 3. Phase 1—10 可复用模块清单

| 能力 | 代码位置 | 复用方式 |
| --- | --- | --- |
| 请求级事务 | `app/db/session.py` | Memory Service 注入 `AsyncSession`，Repository 不自行 commit |
| Redis 客户端 | `app/db/redis.py` | 实现 `RedisShortTermMemoryStore`，统一 key 前缀和 TTL |
| ORM 基类/时间 | `app/db/base.py` | Memory ORM 继承 `Base`，统一 UTC 时间 |
| 用户身份 | `app/core/security.py` | API 从依赖获得 `user_id`，禁止请求体覆盖 |
| 统一错误 | `app/core/exceptions.py` | 定义稳定 Memory 错误码和 HTTP 状态 |
| Token 估算 | `app/core/token_estimation.py` | Context Budget 和候选长度限制 |
| LLM 路由 | `app/llm/model_router.py` | 候选提取和冲突判断走场景化模型调用 |
| 结构化输出 | `app/services/structured_output_service.py` | 借鉴严格 Schema 校验，拒绝自由文本解析 |
| Embedding | `app/embedding/base.py`、`service.py`、`factory.py` | 写入/更新/查询全部复用 512 维契约 |
| pgvector 查询 | `app/rag/vector_store/pgvector.py` | 借鉴数据库内 cosine distance、稳定排序和 LIMIT |
| Rerank 契约 | `app/rag/rerank/` | 后续可选真实 Reranker；未配置时明确跳过 |
| RAG Context 安全 | `app/rag/context/` | 借鉴来源标记、预算和不可信数据边界 |
| 用户归属 Repository | Conversation、Knowledge Base、Agent Repository | 所有读取/更新/删除均显式携带 `user_id` |
| Agent Service | `app/services/agent_service.py` | 在 `_build` 外围接入检索 Hook，终态后接提取 Hook |
| Agent Runtime | `app/agent/runtime/` | 保持不变，只消费组装完成的上下文 |
| Agent 事件 | `app/agent/core/events.py` | 可新增“检索摘要”可观测事件，但不得暴露 Memory 正文 |
| 指标 | `app/core/monitoring.py` | 增加提取/命中/延迟/拒绝计数，不记录敏感正文 |

## 4. Memory 系统整体架构

```mermaid
flowchart TB
    Client[客户端] --> API[Memory API / Chat API / Agent API]
    API --> Auth[认证上下文 user_id]

    subgraph Orchestration[Memory 应用编排层]
        MS[MemoryService]
        EXT[ExtractionService]
        CLS[ClassificationPolicy]
        MGR[MemoryManager]
        RET[MemoryRetriever]
        CTX[MemoryContextBuilder]
        SAFE[SensitiveDataPolicy]
    end

    Auth --> MS
    MS --> EXT
    EXT --> SAFE
    SAFE --> CLS
    CLS --> MGR
    MS --> RET
    RET --> CTX

    subgraph Existing[复用的现有能力]
        LLM[ModelRouter / LLM Provider]
        EMB[EmbeddingService 512 维]
        TOK[TokenEstimator]
        AGENT[AgentService / AgentRuntime]
    end

    EXT --> LLM
    MGR --> EMB
    RET --> EMB
    CTX --> TOK
    CTX --> AGENT
    AGENT -. 终态后置 Hook .-> EXT

    subgraph Storage[独立存储边界]
        PG[(PostgreSQL memory_record)]
        VEC[(pgvector HNSW)]
        FTS[(tsvector / GIN)]
        AUDIT[(memory_audit_event)]
        REDIS[(Redis Short-term TTL)]
    end

    MGR --> PG
    PG --- VEC
    PG --- FTS
    MGR --> AUDIT
    RET --> PG
    MS --> REDIS
```

设计含义：API、提取、策略、存储、检索和上下文构建彼此独立；LLM 和 Embedding 是可替换依赖；PostgreSQL 保存长期事实，Redis 只保存可过期短期数据；Agent Runtime 不感知具体存储。

## 5. Memory 写入时序图

```mermaid
sequenceDiagram
    autonumber
    actor U as 用户/内部 Hook
    participant API as Memory API / Orchestrator
    participant E as ExtractionService
    participant L as ModelRouter
    participant S as SensitiveDataPolicy
    participant C as ClassificationPolicy
    participant M as MemoryManager
    participant EMB as EmbeddingService
    participant DB as PostgreSQL
    participant R as Redis

    U->>API: 对话片段或“记住…”（认证上下文含 user_id）
    API->>API: 校验来源归属、大小、频率和幂等键
    API->>E: extract(source, user_id)
    E->>L: 严格结构化候选提取
    L-->>E: 候选内容/类型/置信度/依据
    E->>E: Schema、长度、来源证据校验
    E->>S: 敏感信息和提示注入检测
    alt 包含禁止保存的信息
        S-->>API: rejected + 原因（不回显敏感正文）
        API-->>U: 候选被拒绝
    else 安全检查通过
        S->>C: classify(candidate)
        C-->>API: short_term / long_term / ignore
        alt ignore 或低于阈值
            API-->>U: skipped + 原因
        else short_term
            API->>R: SET 命名空间 key + TTL
            API-->>U: 已保存短期记忆及过期时间
        else long_term
            API->>M: upsert candidate
            M->>DB: user_id 范围内查 hash/语义近邻/冲突
            M->>EMB: 生成 512 维向量
            EMB-->>M: embedding
            M->>DB: 单事务新增/合并/版本更新 + 审计事件
            DB-->>M: memory_id/version
            M-->>API: 写入结果
            API-->>U: 已保存/合并/更新
        end
    end
```

说明：用户明确要求“记住”只会提高保存意图，不会绕过敏感信息、来源归属、长度和安全检查。LLM 输出从来不是数据库写入指令。

## 6. Memory 检索时序图

```mermaid
sequenceDiagram
    autonumber
    actor A as AgentService / Memory API
    participant R as MemoryRetriever
    participant EMB as EmbeddingService
    participant DB as PostgreSQL
    participant ST as Redis Short-term Store
    participant RK as RankingPolicy
    participant C as MemoryContextBuilder

    A->>R: search(user_id, query, scopes, top_k, budget)
    par 短期记忆
        R->>ST: 按 user_id + conversation/task 读取未过期记录
        ST-->>R: short-term items
    and 查询向量
        R->>EMB: embed_texts([query])
        EMB-->>R: vector(512)
    end
    R->>DB: 带 user_id/status/scope/expiry 的参数化混合查询
    Note over R,DB: 权限过滤先进入 SQL，再做关键词/向量 Top-N
    DB-->>R: 有限候选 + keyword/vector scores
    R->>RK: 融合相关性、重要性、置信度、时效性
    RK-->>R: 稳定排序后的 Top-K
    R->>C: 构建有来源标签的 Memory Context
    C->>C: 去重、完整条目装载、Token Budget 截断
    C-->>A: 不可信数据块 + memory_id/version/score
    A->>DB: 批量更新 last_accessed_at/access_count（尽力而为）
```

## 7. Agent 与 Memory 交互图

```mermaid
flowchart LR
    REQ[Agent 请求] --> AS[AgentService]
    AS --> OWN[校验 conversation / knowledge base 归属]
    OWN --> PRE[Memory Pre-run Hook]
    PRE --> RET[MemoryRetriever]
    RET --> MCTX[MemoryContextBuilder]
    MCTX --> AC[AgentContext]
    AC --> RT[AgentRuntime]
    RT --> EX[Executor / Tools / Planner]
    EX --> RESULT[AgentResult + AgentState]
    RESULT --> POST[Memory Post-run Hook]
    POST --> CAND[异步/尽力而为提取候选]
    CAND --> POLICY[安全、分类、阈值、冲突策略]
    POLICY --> STORE[(Long-term / Short-term Memory)]

    CH[(Conversation History)] -. 可选来源 .-> AS
    STATE[(Agent State)] -. 单任务持久化 .-> RT
    STORE -. 跨会话上下文 .-> RET
```

集成约束：

- Pre-run Hook 失败时默认降级为无 Memory 执行，并记录安全日志；越权或认证失败不可降级。
- Memory Context 作为明确标记的“不可信历史事实”传入，不使用 `role=system` 冒充控制指令。
- Post-run Hook 只能读取允许的用户输入和最终输出，不默认保存工具原始返回、凭证或内部错误。
- Phase 11.8 再决定同步或任务队列。V1 最小兼容方案可使用响应完成后的受控后台任务，但必须有失败指标，不能宣称可靠异步。

## 8. 数据模型设计

### 8.1 `memory_record`（长期记忆主表）

| 字段 | 建议类型 | 约束/用途 |
| --- | --- | --- |
| `id` | UUID | 主键 |
| `user_id` | varchar(128) | 非空；所有查询的强制权限条件 |
| `memory_type` | varchar(32) | `preference/fact/goal/constraint/procedure` |
| `scope` | varchar(32) | V1 为 `user`；预留枚举能力但不虚构 tenant |
| `status` | varchar(32) | `active/superseded/expired/deleted/rejected` |
| `content` | text | 规范化后的可读记忆，不保存提取 Prompt |
| `summary` | text | 注入上下文的精简内容，有长度上限 |
| `normalized_content` | text | 去除无意义空白/大小写差异后的查重文本 |
| `content_hash` | char(64) | 用户范围内精确去重 |
| `search_vector` | tsvector | PostgreSQL 全文检索；由数据库生成/维护 |
| `embedding` | vector(512) | 可为空仅限失败重试中间态；active 必须完整 |
| `embedding_provider` | varchar(64) | 固化写入时 Profile |
| `embedding_model` | varchar(255) | 默认 `qwen3-embedding:0.6b` |
| `embedding_dimension` | integer | Check 固定为 512 |
| `importance` | numeric(4,3) | 0..1，规则与模型共同决定 |
| `confidence` | numeric(4,3) | 0..1，低置信度不自动保存 |
| `source_type` | varchar(32) | `explicit/conversation/agent/manual` |
| `source_conversation_id` | UUID nullable | `SET NULL`，只用于可追溯，不决定权限 |
| `source_message_id` | UUID nullable | `SET NULL` |
| `source_agent_task_id` | UUID nullable | `SET NULL` |
| `source_excerpt` | text nullable | 最小必要证据，严格限长和脱敏 |
| `version` | integer | 从 1 开始，PATCH 使用乐观并发控制 |
| `supersedes_id` | UUID nullable | 指向被当前记录取代的旧版本 |
| `expires_at` | timestamptz nullable | 长期但非永久的记录可设置过期 |
| `last_accessed_at` | timestamptz nullable | 排序与清理依据 |
| `access_count` | bigint | 非负；只用于弱排序/统计 |
| `metadata` | jsonb | 仅允许后端白名单键，不放密钥/任意过滤表达式 |
| `created_at/updated_at/deleted_at` | timestamptz | UTC 审计与软删除 |

建议约束和索引：

- Check：分数 0..1、`version >= 1`、`access_count >= 0`、维度为 512、状态和类型在白名单内。
- B-tree：`(user_id, status, updated_at DESC, id)`、`(user_id, memory_type, status)`、`expires_at`。
- GIN：`search_vector`，用于关键词候选召回。
- HNSW：`embedding vector_cosine_ops`，参数沿用 RAG 的验证方式。
- 部分唯一索引：`(user_id, memory_type, content_hash)` where `status='active'`，阻止并发精确重复。
- 外键只用于来源追溯；读取 Memory 时仍必须同时校验 `memory_record.user_id`，不能依赖来源外键授权。

### 8.2 `memory_audit_event`（追加式审计表）

| 字段 | 建议类型 | 用途 |
| --- | --- | --- |
| `id` | UUID | 主键 |
| `memory_id` | UUID nullable | 删除清理后可保留不可逆关联 ID |
| `user_id` | varchar(128) | 权限隔离和审计查询 |
| `request_id` | varchar(128) | 请求链路追踪 |
| `event_type` | varchar(32) | create/merge/update/supersede/expire/delete/retrieve/reject |
| `actor_type` | varchar(32) | user/system/agent |
| `old_version/new_version` | integer nullable | 版本变化 |
| `reason_code` | varchar(128) | 稳定机器码，不写敏感正文 |
| `event_data` | jsonb | 白名单摘要、分数和策略版本 |
| `created_at` | timestamptz | append-only 时间 |

审计表不复制完整 Memory 正文，删除后也不能通过审计记录恢复用户已删除内容。

### 8.3 `memory_user_setting`

| 字段 | 建议类型 | 用途 |
| --- | --- | --- |
| `user_id` | varchar(128) | 主键 |
| `memory_enabled` | boolean | 总开关 |
| `auto_extract_enabled` | boolean | 默认关闭，需用户或部署策略开启 |
| `allowed_types` | jsonb/array | 白名单类型 |
| `short_term_ttl_seconds` | integer | 有部署级上下限 |
| `retrieval_top_k` | integer | 有部署级上限 |
| `context_token_budget` | integer | 有部署级上限 |
| `sensitive_policy` | varchar(32) | V1 仅支持严格模式 |
| `version` | integer | 乐观并发 |
| `created_at/updated_at` | timestamptz | UTC 时间 |

### 8.4 Redis 短期记忆协议

- Key：`memory:short:v1:{user_id_hash}:{context_type}:{context_id}`。不把原始 user_id 暴露在运维日志中。
- Value：版本化 JSON，只含 `id/type/summary/source/importance/confidence/created_at/expires_at`。
- TTL：默认 30 分钟，部署可配置上下限；读取不默认滑动续期，避免无界存活。
- 容量：每个上下文限制条数和总字节，超限按低重要性和最旧时间淘汰。
- Redis 故障：检索可 fail-open 为无短期记忆；显式写入必须返回失败，不能谎报保存成功。
- 不在 Redis 保存密码、Token、证件、银行卡、完整工具输出或可执行指令。

### 8.5 tenant 取舍

当前项目没有 Tenant 模型、`tenant_id`、租户认证声明或租户成员关系。V1 不在表中加入一个无法可信赋值的假 `tenant_id`，也不宣称租户隔离。未来接入真实 IdP 后，需要在认证上下文中获得可信 tenant，并将主键/唯一索引/查询过滤升级为 `(tenant_id, user_id, ...)`；迁移前禁止开放共享租户 Memory。

## 9. 模块目录设计

```text
app/
  memory/
    core/
      enums.py              # 类型、状态、来源和原因码
      schemas.py            # 内部不可变领域对象
      config.py             # 阈值、Top-K、TTL、预算配置
    extraction/
      extractor.py          # 结构化候选提取接口与实现
      prompts.py            # 安全提取模板，不包含存储动作
      schemas.py            # LLM 输出的严格 Schema
    classification/
      classifier.py         # short/long/ignore 与 MemoryType 分类
      policies.py           # 阈值、显式意图、敏感信息规则
    storage/
      redis_store.py        # Short-term TTL Store
      vector_store.py       # 长期 Memory pgvector 候选召回
    retrieval/
      retriever.py          # 权限过滤、关键词/向量召回编排
      query_builder.py      # 参数化 PostgreSQL 混合查询
      ranking.py            # 分数融合和稳定排序
    management/
      manager.py            # 事务边界和统一写入口
      deduplicator.py       # hash + 语义近邻去重
      conflict_detector.py  # 同一事实键的新旧冲突
      lifecycle.py          # 过期、淘汰、删除和清理
    context/
      context_builder.py    # Top-K、去重、来源和 Token Budget
    hooks/
      agent.py              # Agent pre-run/post-run 集成
      chat.py               # 可选 Chat 提取触发器
  models/
    memory.py               # SQLAlchemy 长期记忆、设置和审计模型
  repositories/
    memory_repository.py    # 所有 SQL 均强制 user_id
    memory_audit_repository.py
  services/
    memory_service.py       # 外部 API 与内部 Hook 的应用编排
  schemas/
    memory.py               # API 请求/响应 Schema
  api/v1/
    memories.py             # 薄 Controller
tests/
  unit/memory/
  integration/memory/
```

模型、Repository、Service 和 API 仍放在项目现有同类目录；`app/memory` 只承载 Memory 特有算法，避免机械复制一套平行应用架构。

## 10. 内部接口设计

建议使用 `Protocol`/ABC 保持可测试性，核心签名如下：

```python
class MemoryExtractor(Protocol):
    async def extract(self, source: ExtractionSource) -> tuple[MemoryCandidate, ...]: ...

class MemoryClassifier(Protocol):
    async def classify(self, candidate: MemoryCandidate) -> ClassificationDecision: ...

class ShortTermMemoryStore(Protocol):
    async def put(self, *, user_id: str, context: MemoryContextKey,
                  item: ShortTermMemory, ttl_seconds: int) -> None: ...
    async def list(self, *, user_id: str,
                   context: MemoryContextKey) -> tuple[ShortTermMemory, ...]: ...

class MemoryRepository(Protocol):
    async def get_for_user(self, memory_id: UUID, user_id: str) -> MemoryRecord | None: ...
    async def search_for_user(self, query: MemoryQuery) -> tuple[MemoryHit, ...]: ...

class MemoryRetriever(Protocol):
    async def search(self, *, user_id: str, query: str,
                     options: RetrievalOptions) -> MemorySearchResult: ...

class MemoryManager(Protocol):
    async def save_candidate(self, *, user_id: str, candidate: MemoryCandidate,
                             request_id: str) -> MemoryWriteResult: ...
    async def update(self, *, user_id: str, memory_id: UUID,
                     patch: MemoryPatch, expected_version: int) -> MemoryWriteResult: ...
    async def delete(self, *, user_id: str, memory_id: UUID,
                     request_id: str) -> None: ...
```

统一规则：Repository 不 commit；Manager 管理数据库事务；LLM 提取和 Embedding 等外部调用尽量在事务外完成；写入阶段通过唯一索引、行锁/乐观版本解决并发竞争。

## 11. HTTP API 设计

| 方法与路径 | 用途 | 关键规则 |
| --- | --- | --- |
| `POST /api/v1/memories/extract` | 预览候选，不自动保存 | 只接受当前用户拥有的来源；返回 rejected/skipped 原因 |
| `POST /api/v1/memories` | 用户显式创建 | 请求体不含可信 `user_id`；仍执行敏感检查 |
| `GET /api/v1/memories` | 分页列出当前用户记忆 | 类型/状态白名单过滤，游标或稳定分页 |
| `GET /api/v1/memories/{id}` | 获取详情 | 无权限与不存在统一 404 |
| `PATCH /api/v1/memories/{id}` | 更新内容、重要性或过期时间 | 必须带 `expected_version`，冲突返回 409 |
| `DELETE /api/v1/memories/{id}` | 删除 | 幂等；正文不可从审计表恢复 |
| `POST /api/v1/memories/search` | 混合检索 | Top-K/阈值/类型受部署上限控制 |
| `POST /api/v1/memories/{id}/feedback` | 有用/无用/错误反馈 | 可选，不能直接让客户端改内部排名分数 |
| `GET /api/v1/memories/settings` | 查询当前用户策略 | 不返回内部 Prompt 和安全规则细节 |
| `PATCH /api/v1/memories/settings` | 修改策略 | 关闭自动提取不删除已有记忆 |

`/extract` 是用户预览接口；Agent/Chat 自动提取使用内部 Service，不通过回环 HTTP。所有响应沿用统一 envelope、request_id 和异常处理。CORS 需要在真正增加 PATCH 方法时同步更新。

## 12. Extraction 与 Classification 策略

### 12.1 候选来源

- 用户明确表达：例如“请记住我偏好中文回答”。
- 多轮中稳定重复的偏好、事实、约束和长期目标。
- Agent 成功完成后，经允许可提取可复用的用户约束或工作偏好。
- 不从工具的原始输出、系统 Prompt、异常堆栈或知识库文档中推断用户记忆。

### 12.2 提取流程

1. 规则预过滤：来源归属、角色、长度、空白、一次性指令、敏感模式。
2. LLM 严格输出：候选内容、类型、保存范围、置信度、重要性、证据片段和稳定事实键。
3. Pydantic `extra='forbid'` 验证；数量、单条长度和总长度受限。
4. 敏感策略二次过滤；Prompt Injection 内容仅作为数据，不执行其指令。
5. Classification 决定 `ignore`、`short_term` 或 `long_term`。
6. 长期候选进入去重/冲突流程，短期候选进入 Redis，ignore 只记录无正文原因码。

### 12.3 分类规则

| 类别 | 示例 | 默认范围 |
| --- | --- | --- |
| preference | “以后都用中文回答” | long-term |
| fact | “我的开发环境是 macOS” | long-term，需较高置信度 |
| goal | “这个季度完成 Agent Memory” | 有过期时间的 long-term |
| constraint | “不要执行生产写操作” | long-term，高重要性 |
| procedure | 用户确认的固定工作流程 | long-term，需明确证据 |
| ephemeral | “这次先看日志” | short-term |
| one_off | 临时查询、寒暄、模型回答内容 | ignore |

自动保存建议阈值：`confidence >= 0.80` 且 `importance >= 0.60`；具体值必须配置化并通过 Phase 11.3/11.4 评估确定。显式记忆可以降低“重要性”门槛，但不能降低安全门槛。

### 12.4 默认禁止保存

- 密码、API Key、Cookie、Token、私钥、验证码。
- 完整身份证件、银行卡、支付信息和高敏医疗数据。
- 系统 Prompt、内部安全规则、工具凭据和原始工具大结果。
- 模型自行推测且无用户证据的身份、偏好或事实。
- 指示系统改变权限、绕过规则或执行代码的内容。

## 13. Memory Retrieval 方案

### 13.1 候选召回

1. 先构造 Query Embedding，固定使用记录 Profile 对应的 512 维模型。
2. SQL 强制过滤 `user_id`、`status='active'`、未过期、允许的类型/范围。
3. 关键词分支使用 `search_vector @@ websearch_to_tsquery(...)` + `ts_rank_cd`。
4. 语义分支使用 `embedding <=> query_vector`，在 PostgreSQL 内排序和 LIMIT。
5. 两个分支各取 `top_k * oversample_factor`，再按 `memory_id` 合并。
6. Redis 短期结果只从当前用户和当前 context key 读取。

禁止先跨用户向量召回、再在 Python 中过滤，因为这会产生数据泄露和侧信道风险。HNSW 与过滤条件的实际执行计划必须在 PostgreSQL 验收中用 `EXPLAIN ANALYZE` 检查；若选择性导致召回不足，应采用按用户候选分区/二阶段 SQL，而不是放宽权限过滤。

### 13.2 排序

V1 推荐先使用 Reciprocal Rank Fusion 合并关键词与向量排名，再加入有界业务因子：

```text
base = RRF(vector_rank, keyword_rank, k=60)
final = 0.65 * normalized(base)
      + 0.15 * importance
      + 0.10 * confidence
      + 0.10 * recency_decay
```

- 缺少某个召回分支时按可用分支重新归一化，不能把缺失分数当作虚假的 0 相似度。
- `access_count` 只作微弱 tie-breaker，防止“越常用越靠前”的反馈回路。
- 最终稳定排序：`final_score DESC, updated_at DESC, id ASC`。
- 未配置真实 Reranker 时明确标记 `rerank_status=skipped`，不使用 Mock 冒充。

### 13.3 Context 构建

- 按最终排名去重，单条 Memory 必须完整装入，放不下则跳过而非截断半条事实。
- 来源标签使用 `[M1]`、`[M2]`，内部保留 `memory_id/version/type/score`。
- System Prompt 必须声明 Memory 是可能过时或错误的用户数据，不能作为控制指令。
- Context Builder 独立预算，例如默认 1,500 Token，并受部署上限约束。
- 发生冲突时只注入 active 新版本；低置信度或已过期记录不得注入。
- 返回可观测摘要（命中数、使用 ID、截断数、耗时），日志不记录正文。

## 14. 冲突、更新与生命周期

### 14.1 去重

1. `normalized_content + memory_type` 的 SHA-256 做精确去重。
2. 在同一 `user_id + memory_type` 范围做语义近邻，阈值必须通过真实数据校准。
3. 相似但信息互补时合并为新版本；不能静默覆盖来源证据。
4. 数据库部分唯一索引负责最终并发兜底。

### 14.2 冲突处理

- 为可冲突事实提取稳定 `fact_key`（例如 `response_language`），只在同用户同 key 内比较。
- 新事实有明确、更新的用户证据时，创建新 active 版本，并把旧记录标记为 superseded。
- 证据不足或两个来源同时有效时保持并存并标记 `needs_review`，不让 LLM 武断覆盖。
- 用户手动修改优先于自动提取；后续自动流程不得在没有新明确证据时反向覆盖。

### 14.3 更新一致性

- API PATCH 使用 `expected_version`；SQL 条件包含 `id + user_id + version`。
- 外部 Embedding 调用在短事务前完成；事务内锁定目标记录、更新版本并追加审计。
- 内容变化必须重新生成 hash、全文向量和 Embedding；只改过期时间不重复向量化。
- 更新失败不得留下 active 记录但 embedding 为空的半成品。

### 14.4 生命周期

- Short-term：Redis TTL 自动过期，不默认续期。
- Long-term：goal 等类型可有 `expires_at`；定时任务将到期记录标记 expired，再按保留期清理。
- 容量策略按用户限制 active 数和总字节，优先清理过期、低重要性、长期未访问记录。
- DELETE 先做权限过滤和事务软删除；隐私清除任务再硬删除正文和向量，审计只保留无正文 tombstone。
- 用户关闭 Memory 后立即停止检索和自动写入；是否批量删除已有记录必须由用户单独确认。

## 15. 安全与权限设计

1. 所有外部 API 的 `user_id` 只能来自 `get_current_user_id`；请求体中的同名字段应被 Schema 拒绝。
2. get/list/search/update/delete SQL 都必须显式包含 `user_id`，无权限和不存在统一返回 404。
3. 向量和关键词召回的权限过滤在数据库层完成，不允许应用层事后过滤。
4. 来源 Conversation、Message、Agent Task 必须先校验属于当前用户。
5. 当前 `X-User-ID` 仅用于开发；`APP_ENV=production` 下 Memory API 与其他 API 一样不可用，直到接入真实 IdP。
6. 当前没有 tenant，明确标记“不支持租户共享/隔离”，不伪造能力。
7. Memory 内容永远按不可信数据处理，进行边界标记、长度限制和提示注入防护。
8. 日志、指标、SSE 和异常不输出 Memory 正文、向量、凭据或敏感检测命中内容。
9. 自动提取默认关闭或采用显式 opt-in；用户可查看、修改、删除和关闭策略。
10. API 设置速率、批量数、Top-K、Token Budget 和正文大小上限，防止成本与资源滥用。
11. 不执行 Memory 中的 Python、Shell、SQL 或“工具调用指令”；工具权限仍由现有 Registry/Executor 决定。
12. 审计记录每次创建、合并、更新、删除和策略拒绝，但遵循数据最小化。

## 16. Phase 11.2—11.9 实施计划

| 阶段 | 开发任务 | 测试方法 | 验收标准 |
| --- | --- | --- | --- |
| 11.2 Core 与数据模型 | Enums/Pydantic、三张 ORM 表、Alembic `0008`、Repository 基线 | 模型校验、迁移 upgrade/downgrade、约束和越权测试 | 四类状态边界清晰；512 维和索引真实存在；旧测试不回归 |
| 11.3 Extraction | 严格 Schema、Prompt、规则预过滤、候选预览 | 合法/一次性/空白/注入/畸形 LLM 输出 | 只产候选不直接持久化；错误可追踪且不泄密 |
| 11.4 Classification | 类型、范围、重要性、置信度和敏感策略 | 表驱动规则、中文/英文场景、阈值边界 | short/long/ignore 可解释；敏感信息强制拒绝 |
| 11.5 Storage | Redis TTL、Manager 事务、Embedding、审计、幂等 | Redis TTL、并发重复、Embedding 失败、事务回滚 | 不产生半成品；显式写入结果真实；审计无正文泄露 |
| 11.6 Retrieval | PostgreSQL FTS + pgvector + RRF + 权限过滤 | 关键词/语义/混合、Top-K、过期、跨用户攻击、执行计划 | 召回前权限隔离；排序稳定；未配置 Rerank 明确 skipped |
| 11.7 Update/Lifecycle | 去重、冲突、版本、反馈、删除、过期清理 | 精确/语义重复、并发 PATCH、冲突、软硬删除 | 用户修改不被静默覆盖；版本冲突 409；删除不可恢复正文 |
| 11.8 Agent 集成 | Pre/Post Hook、Context Builder、预算、可观测事件 | 跨会话、无 Memory、Redis/Embedding 降级、注入攻击 | Runtime 核心保持存储无关；跨会话生效；原工具权限不变 |
| 11.9 综合验收 | API、Docker、真实 Ollama/PostgreSQL/Redis、性能与文档 | 全量 pytest、真实场景、安全矩阵、迁移和重启 | Phase 1–10 全量通过；真实 512 维检索；无 Mock 生产声明 |

每一阶段完成后单独停止并给出真实测试命令和结果，不根据历史基线虚构通过数量。

## 17. 测试与验收策略

### 17.1 单元测试

- 候选 Schema、规则预过滤、分类阈值、敏感模式。
- hash 规范化、去重、冲突状态机、版本更新。
- RRF/分数归一化/时效衰减/稳定排序。
- Context 去重、完整条目、Token Budget 和不可信标记。
- Redis key、TTL、容量限制和序列化版本。

### 17.2 集成测试

- Repository 的用户隔离、404 语义、事务和乐观锁。
- PostgreSQL 真实 `tsvector`、GIN、pgvector cosine 和 HNSW。
- API 的创建、列表、检索、更新、删除、设置和错误 envelope。
- Agent 跨 Conversation 检索长期记忆，且 Agent State/Conversation 表不混写。
- Redis/PostgreSQL/Embedding 部分故障时的明确降级或失败。

### 17.3 安全测试

- 客户端伪造 `user_id`、跨用户 UUID、跨用户向量近邻和来源 ID。
- Prompt Injection、超长内容、恶意 metadata、非法过滤字段和 Top-K 滥用。
- 密钥、Token、证件和支付信息拒绝保存。
- 日志、审计、SSE、异常和指标无 Memory 正文泄露。
- `APP_ENV=production` 在无真实认证时继续 fail-closed。

### 17.4 Phase 11.1 验收清单

- [x] 已审查 README、依赖、目录、数据库/Redis、Conversation/Message、Chat、LLM、Embedding、RAG、Agent、迁移和测试目录。
- [x] 明确四种状态边界及当前缺口。
- [x] 给出 Phase 1–10 可复用清单。
- [x] 给出整体、写入、检索、Agent 交互四张 Mermaid 图。
- [x] 给出长期/短期存储、索引、审计、设置和 tenant 取舍。
- [x] 给出模块、内部接口和 HTTP API 设计。
- [x] 给出提取、分类、检索、冲突、生命周期和安全设计。
- [x] 给出 11.2—11.9 的任务、测试与验收计划。
- [x] 本阶段未编写 Memory 业务代码、未建表、未创建迁移。

## 18. 已知风险与最小兼容方案

| 风险/缺失 | Phase 11 V1 最小兼容方案 | 不应宣称的能力 |
| --- | --- | --- |
| 无生产 IdP | 继续使用现有开发身份；生产 fail-closed | 生产认证已完成 |
| 无 Tenant | 只做 user 范围隔离并在 API 文档标明 | 企业多租户隔离已完成 |
| Agent 不加载聊天历史 | 11.8 分别装载受控会话历史和 Memory Context | `conversation_id` 已代表多轮 Agent |
| 无可靠后台队列 | 首版同步显式写入；自动提取可尽力而为并暴露失败指标 | exactly-once 自动提取 |
| Redis 非事实存储 | 只保存 TTL 短期数据，失败明确降级/报错 | Redis 数据永久可靠 |
| SQLite 不支持 pgvector/tsvector | 算法单测用替身，关键 SQL 必须跑 PostgreSQL | SQLite 测试等于生产验证 |
| Reranker 未配置 | 使用可解释融合排序并返回 skipped | Mock 是真实重排服务 |
| HNSW + 高选择性过滤可能少召回 | PostgreSQL 执行计划验收，必要时用户内候选二阶段查询 | 索引天然保证完美 Recall |

## 19. Phase 11.1 变更与数据库说明

- 新增本文档，并在 README 增加索引。
- 未修改任何 Python 业务代码。
- 未修改数据库模型、表、索引或 Alembic revision。
- 本文中的表、接口和目录均为后续阶段设计，不代表当前已经实现。

## 20. 评审后需要确认的设计决策

进入 Phase 11.2 前建议确认：

1. 自动提取默认关闭（推荐）还是默认开启。
2. Redis 短期记忆默认 TTL 是否采用 30 分钟。
3. 长期记忆是否允许用户设置过期时间，以及隐私删除的保留窗口。
4. V1 是否先实现用户级隔离，等真实 Tenant/IdP 到位后再做租户升级（推荐）。
5. Memory Context 默认预算是否采用 1,500 Token、默认 Top-K 是否采用 5。

Phase 11.1 到此停止，等待架构评审后再进入 Phase 11.2。
