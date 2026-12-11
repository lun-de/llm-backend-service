# Phase 12.2：目标架构、数据库与 Workflow API 设计

> 文档状态：目标方案评审稿  
> 设计日期：2026-11-27  
> 输入基线：`phase-12.1-current-architecture-analysis.md`  
> 阶段边界：本阶段只做设计，不安装 LangGraph、不修改业务代码、不创建数据库迁移、不注册 API

## 1. 设计目标

Phase 12 在现有 LLM Backend Service 上新增企业级 Workflow 执行能力，同时保留现有 Chat、Agent、Tool、RAG、Memory 和 Conversation API。

目标不是用 LangGraph 重写现有系统，而是建立一个独立编排层：

```text
Workflow 负责：节点、路由、并行、暂停、恢复、Checkpoint 和生命周期
现有 Service 负责：LLM、Agent、Tool、RAG、Memory、Conversation 的真实业务能力
```

必须满足：

1. Graph 定义和 Graph 执行分离。
2. Graph 编译实例按进程复用，不在每个请求中重新构建。
3. Workflow State、业务 Task、Execution Record、Checkpoint 严格分离。
4. API/SSE 断开不能终止持久化任务。
5. 服务重启后可以基于业务任务和 Checkpoint 恢复。
6. Human-in-the-Loop 的审批、恢复和外部副作用必须幂等。
7. 所有资源访问继续使用后端可信 `user_id` 校验。
8. 当前没有 tenant 身份模型，V1 明确只承诺 user scope 隔离。
9. Graph Node 只负责薄编排，业务逻辑放在可独立测试的 Service/Adapter 中。
10. 原有 API 和 331 项回归测试必须继续通过。

## 2. 关键架构决策

### 2.1 新增编排层，不替换现有 Agent Runtime

LangGraph Workflow 与现有 Agent Runtime 的关系是“包含/调用”，不是“替换”：

- 简单 LLM/Tool/RAG/Memory 步骤可以由专用 Node Adapter 调用现有 Service。
- 需要自主多步推理时，Workflow 的 Agent Node 调用现有 `AgentRuntime`。
- 现有 `/api/v1/agents` 保持原有行为和状态模型。
- Workflow Task 不复用 `agent_task`；Agent Task 可以作为 Workflow Node 的子任务引用。

### 2.2 业务数据库是任务事实来源

`workflow_task.status` 是 Workflow 的业务状态事实来源。LangGraph Checkpoint 只说明图在某个 thread 上保存过执行状态，不能单独证明业务任务完成。

```text
workflow_task             -> 用户看到的业务任务与最终状态
workflow_execution        -> 每次 start/resume/retry 的执行尝试
workflow_node_execution   -> 节点尝试、幂等与外部副作用边界
workflow_approval         -> 人工审批事实与审计
workflow_event            -> SSE/历史查询的公开事件
LangGraph checkpoint 表   -> 图 channel/version/pending writes 等恢复状态
```

### 2.3 API 进程不承载生产任务生命周期

生产目标采用独立 Worker：

- API 创建业务 Task 并提交事务后立即返回 `202 Accepted`。
- Worker 从 PostgreSQL 原子领取可执行 Task。
- Worker 调用编译后的 LangGraph。
- Graph 状态由 PostgreSQL Checkpointer 保存。
- API 进程重启、SSE 断开不影响 Worker 中的任务。
- Worker 崩溃后 Lease 过期，其他 Worker 可以根据 Task + Checkpoint 接管。

开发和单元测试可使用 In-Process Dispatcher，但生产配置必须拒绝 In-Memory Checkpointer 和仅进程内 Dispatcher。

### 2.4 PostgreSQL 同时承载业务表和 Checkpoint，但逻辑隔离

- 业务表由现有 SQLAlchemy/Alembic 管理。
- LangGraph Checkpoint 使用官方 PostgreSQL Checkpointer 管理的兼容表结构。
- 推荐将 Checkpoint 放入独立 schema，例如 `langgraph_checkpoint`。
- Checkpointer 使用独立连接池，避免把 SQLAlchemy `AsyncSession` 传入官方 Saver。
- 两者可以连接同一个 PostgreSQL 实例，但不能共享请求级 Session。

### 2.5 State 只保存可恢复业务数据

以下内容不得进入 Checkpoint State：

- SQLAlchemy Session、Repository 或 Service 实例。
- LLM/Ollama/OpenAI Client。
- Redis Client、文件句柄、Coroutine、Task、Queue、Lock。
- API Key、Token、Cookie、密码。
- 模型隐藏推理过程。
- 可由数据库 ID 重新加载的大型原始文档或完整检索结果。

依赖通过每次执行创建的 `WorkflowRuntimeContext` 注入，State 只保存 JSON 可序列化数据和资源 ID。

## 3. Phase 12 目标逻辑架构

```mermaid
flowchart TB
    Client[Client] --> API[Workflow API]
    API --> Service[WorkflowService]
    Service --> TaskRepo[Workflow Task Repository]
    Service --> ApprovalService[Approval Service]
    Service --> EventQuery[Event Query Service]

    TaskRepo --> DB[(PostgreSQL Business Tables)]
    ApprovalService --> DB
    EventQuery --> DB

    Worker[Workflow Worker] --> Claimer[Task Claimer + Lease]
    Claimer --> DB
    Worker --> Manager[WorkflowExecutionManager]
    Manager --> Registry[GraphRegistry]
    Registry --> Compiled[Compiled Graph Instances]
    Manager --> RuntimeContext[WorkflowRuntimeContext]
    Manager --> Checkpointer[LangGraph Checkpointer]
    Checkpointer --> CPDB[(PostgreSQL Checkpoint Schema)]

    Compiled --> Nodes[Thin Graph Nodes]
    Nodes --> AgentAdapter[Agent Node Adapter]
    Nodes --> ToolAdapter[Tool Node Adapter]
    Nodes --> RAGAdapter[RAG Node Adapter]
    Nodes --> MemoryAdapter[Memory Node Adapter]
    Nodes --> LLMAdapter[LLM Node Adapter]

    AgentAdapter --> ExistingAgent[Existing AgentRuntime]
    ToolAdapter --> ExistingTool[Existing ToolRegistry/Executor]
    RAGAdapter --> ExistingRAG[Existing RAG/Retrieval Service]
    MemoryAdapter --> ExistingMemory[Existing Memory Services]
    LLMAdapter --> ExistingLLM[Existing ModelRouter]

    Manager --> EventWriter[Workflow Event Writer]
    EventWriter --> DB
    DB --> SSE[SSE Backlog + Live Subscription]
    SSE --> Client
```

## 4. 目标目录结构

目录遵循现有项目风格，新增 `app/workflow` 领域，不把业务逻辑全部堆在一个 Graph 文件中：

```text
app/
├── workflow/
│   ├── core/
│   │   ├── enums.py                 # Task/Execution/Approval/Event 状态
│   │   ├── state.py                 # BaseWorkflowState 与子状态契约
│   │   ├── context.py               # 非持久化 RuntimeContext
│   │   ├── reducers.py              # 并行安全 Reducer
│   │   ├── commands.py              # 内部控制命令契约
│   │   ├── errors.py                # Workflow 错误分类
│   │   └── events.py                # 安全公开事件
│   ├── engine/
│   │   ├── registry.py              # Graph Definition Registry
│   │   ├── builder.py               # Builder 协议和通用构建校验
│   │   ├── compiler.py              # Checkpointer 注入和编译缓存
│   │   ├── manager.py               # invoke/stream/resume/cancel 编排
│   │   └── lifecycle.py             # Task 与 Execution 状态协调
│   ├── checkpoint/
│   │   ├── base.py                  # 项目内 Checkpointer 配置抽象
│   │   ├── memory.py                # test/development
│   │   └── postgres.py              # 官方 PostgreSQL Saver Adapter
│   ├── reliability/
│   │   ├── policy.py                # Retry/Timeout/Fallback 策略
│   │   ├── classifier.py            # 错误分类
│   │   └── idempotency.py           # 节点副作用幂等门禁
│   ├── approval/
│   │   ├── service.py               # 创建/决策/恢复
│   │   └── schemas.py
│   ├── events/
│   │   ├── service.py               # sequence、持久化和脱敏
│   │   └── stream.py                # backlog + live/heartbeat
│   ├── adapters/
│   │   ├── llm.py
│   │   ├── agent.py
│   │   ├── tool.py
│   │   ├── rag.py
│   │   ├── memory.py
│   │   └── conversation.py
│   ├── nodes/
│   │   ├── base.py                  # Node 包装器、指标和错误转换
│   │   └── reconciliation/          # 对账业务节点薄层
│   ├── graphs/
│   │   ├── reconciliation.py        # 图拓扑、Edge、Route、Subgraph
│   │   └── registry.py              # 内建 Workflow 注册
│   └── worker/
│       ├── dispatcher.py            # 调度抽象
│       ├── in_process.py            # 开发/测试实现
│       ├── postgres.py              # PostgreSQL Claim/Lease
│       └── runner.py                # 独立 Worker 生命周期
├── models/
│   └── workflow.py                  # 业务 ORM 模型
├── repositories/
│   └── workflow_repository.py       # Task/Execution/Node/Approval/Event
├── schemas/
│   └── workflow.py                  # HTTP 请求/响应契约
├── services/
│   └── workflow_service.py          # API 应用服务
└── api/v1/
    └── workflows.py                 # 薄 Controller + SSE
```

具体实现时可以按职责继续拆分 Repository 文件，但依赖方向必须保持不变。

## 5. 模块职责与依赖关系

### 5.1 GraphDefinition

每种 Workflow 通过不可变 Definition 注册：

```text
name
version
description
state_schema
input_model
output_model
builder
default_policy
required_capabilities
```

Definition 不持有请求级 Session。相同 `name + version` 不允许重复注册。

### 5.2 GraphRegistry

职责：

- 注册和查询 Workflow Definition。
- 根据 `workflow_type + version` 返回定义。
- 拒绝未知或重复定义。
- 暴露可观测的 Workflow 元数据，不暴露内部 Node Handler。

Registry 在应用/Worker 启动阶段构建，启动完成后视为只读。

### 5.3 GraphCompiler

职责：

- 将 Definition Builder 编译为 LangGraph Compiled Graph。
- 注入统一 Checkpointer。
- 按 `workflow_type + version + checkpointer identity` 缓存编译实例。
- 在启动时校验起点、终点、Node 名称、State Reducer 和路由目标。

Compiled Graph 按进程复用。Graph 本身不保存某次请求的可变状态，因此可并发调用；每次执行通过独立 `thread_id`、State 和 Runtime Context 隔离。

### 5.4 WorkflowExecutionManager

职责：

- 创建/恢复一次 `workflow_execution`。
- 组装 LangGraph `configurable.thread_id`；业务 Graph 版本由 Task 冻结。
- 创建非持久化 `WorkflowRuntimeContext`。
- 调用 `ainvoke`、`astream` 或 `Command(resume=...)`。
- 将 Graph 结果映射成业务 Task 状态。
- 记录 Workflow/Node 事件、耗时、错误和重试。
- 检查 durable pause/cancel 标记。
- 不处理 HTTP Response 或 SSE 文本编码。

### 5.5 Worker/Dispatcher

职责：

- API 只调用 Dispatcher 提交任务，不直接执行长任务。
- Worker 使用 `SELECT ... FOR UPDATE SKIP LOCKED` 原子领取任务。
- Claim 写入 `lease_owner`、`lease_expires_at` 和心跳时间。
- 执行期间续租；Worker 崩溃后任务可以重新领取。
- 只恢复状态为 queued/retry_scheduled/resuming 或 Lease 已失效的可恢复任务。
- 终态任务、未满足审批的任务、人工暂停任务不能被领取。

PostgreSQL 是队列事实来源。Redis 未来可作为低延迟唤醒/通知优化，但不能成为唯一任务来源。

### 5.6 Node Adapter

Adapter 把 LangGraph 输入转换为现有 Service 契约：

| Adapter | 调用的现有能力 | 关键约束 |
| --- | --- | --- |
| LLM | `ModelRouter` | 不创建 Provider Client；复用场景路由和 Usage |
| Agent | `AgentRuntime` | 新 task ID；结果摘要写 State，完整事件留在 Agent 表 |
| Tool | `ToolRegistry/ToolExecutor` | 后端构造可信 Context；继续执行白名单和权限检查 |
| RAG | `RetrievalService/RAGService` | 每次调用独立 Session；继续 owner 校验和引用过滤 |
| Memory | `MemoryRetriever/MemoryManager` | Memory 与 Workflow State 分离；按用户设置执行 |
| Conversation | `ConversationService/ContextService` | 只读取已授权会话或保存明确产物 |

### 5.7 依赖规则

```mermaid
flowchart LR
    API --> WorkflowService
    WorkflowService --> Repository
    WorkflowService --> Dispatcher
    Worker --> ExecutionManager
    ExecutionManager --> Registry
    ExecutionManager --> Checkpointer
    ExecutionManager --> EventService
    Registry --> GraphBuilder
    GraphBuilder --> Nodes
    Nodes --> Adapters
    Adapters --> ExistingServices[Existing Services]
    ExistingServices --> ExistingRepositories[Existing Repositories]
```

禁止的反向依赖：

- 现有 Agent/RAG/Memory 模块不得依赖 `app.workflow`。
- Repository 不得调用 Graph 或 Node。
- Graph Builder 不得创建数据库 Session 或网络 Client。
- Node 不得导入 FastAPI Request/Response。
- API 不得直接操作 LangGraph Checkpoint 表。

## 6. Workflow State 设计

### 6.1 四类状态继续分离

| 状态 | 保存位置 | 生命周期 |
| --- | --- | --- |
| Workflow State | LangGraph Checkpoint | 一个 Workflow thread 的节点间状态 |
| Workflow Task/Execution | 业务表 | 用户可查询的任务事实和执行尝试 |
| Agent Working State | 现有 Agent 表/Runtime | Agent Node 内部自主循环 |
| Long-term Memory | 现有 Memory 表 | 用户跨任务/跨会话知识 |

### 6.2 BaseWorkflowState

使用 `TypedDict`/LangGraph State Schema，基础字段保持小而稳定：

```text
identity
├── workflow_id
├── execution_id
├── workflow_type
└── workflow_version

control
├── phase
├── route
├── stop_requested
└── terminal_reason

data
├── input_ref / normalized_input
├── node_results
├── branch_results
├── warnings
└── errors

output
├── result
└── report_ref
```

`user_id` 的事实来源是 `workflow_task` 和可信 Runtime Context。即使 State 中为审计保存 user ID，Node 也不能采用客户端 State 覆盖身份。

### 6.3 Reducer 规则

并行分支只能更新带明确 Reducer 的字段：

- `branch_results`：按稳定 branch ID 合并，重复 ID 必须内容一致，否则报 State Conflict。
- `warnings/errors`：追加并按事件 ID 去重。
- `metrics/counters`：仅对声明可交换的数值执行求和。
- `messages`：只有专门 Agent Subgraph 才使用消息 Reducer，基础 State 不默认携带消息历史。
- `result/current_phase/route`：单写字段，不允许 Fan-out 分支同时修改。

禁止用普通 `dict.update()` 静默覆盖并行结果。Reducer 必须满足确定性、结合律，并尽量满足交换律，保证不同并发完成顺序得到相同结果。

### 6.4 Runtime Context

不进入 Checkpoint 的执行上下文包含：

```text
trusted user_id
workflow_id / execution_id / request_id
Settings
SessionFactory
ModelRouter
ToolRegistry / ToolExecutor factory
Embedding/RAG/Memory/Agent adapter factory
Event writer
Metrics
cancellation / pause checker
```

数据库 Node 每次通过 `SessionFactory` 创建自己的 Session。Fan-out 分支禁止共享一个 `AsyncSession`。

## 7. Graph 生命周期与并发安全

### 7.1 启动阶段

```text
load settings
 -> initialize checkpoint pool
 -> register workflow definitions
 -> compile graphs once
 -> validate graph metadata
 -> start dispatcher/worker
```

### 7.2 执行阶段

每个任务使用服务端生成的：

```text
workflow_id = UUID
thread_id = workflow_id 的稳定、全局唯一服务端表示
execution_id = 每次 start/resume/retry 新 UUID
```

客户端不能指定任意 `thread_id`。LangGraph 的 `checkpoint_ns` 保留给 Subgraph
内部命名空间，不被复用为业务版本字段；业务版本由 `workflow_task.workflow_version`
冻结，避免越权和恢复到错误拓扑。

### 7.3 并发限制

并发控制分层：

- Worker 全局最大并发 Workflow 数。
- 每种 Workflow 的最大并发数。
- 单 Workflow 最大 Fan-out 数。
- LLM/Embedding/Tool 继续使用现有 Provider/Executor 信号量。
- 单用户可运行任务上限。
- 单节点 Timeout 和 Workflow 总时限。

资源限制必须由服务端配置决定，客户端只能收紧，不能扩大。

## 8. Checkpoint 方案

### 8.1 开发与测试

- 单元测试使用官方/兼容的内存 Saver。
- 开发环境允许内存 Saver，但必须清楚标记“不支持进程重启恢复”。
- 测试每个用例使用独立 Checkpointer，避免 thread 泄漏。

### 8.2 生产

- 使用 LangGraph 官方 PostgreSQL Checkpointer 包。
- 使用独立的 psycopg/官方要求连接池，而不是 SQLAlchemy AsyncSession。
- 启动或部署迁移阶段显式执行官方 Saver setup，不能在每个请求中 setup。
- Checkpoint schema 与业务表逻辑隔离。
- 生产启动校验禁止 `memory` backend。

### 8.3 Checkpoint 查询边界

- 外部 API 不返回原始 Checkpoint Blob、内部 Channel 或完整 Prompt。
- 查询 Workflow State 时先用 `workflow_id + authenticated user_id` 校验 Task 所有权。
- Service 再使用 Task 中服务端生成的 `thread_id` 查询 Checkpointer。
- 对外只返回经过 Schema 过滤的 State Summary。

### 8.4 一致性边界

业务表和官方 Checkpointer 可能使用不同事务，因此不能假设原子提交。采用可恢复的状态协调：

1. Execution 标记 running。
2. Graph 执行并由 Checkpointer 保存状态。
3. Node/Workflow 事件以幂等键追加。
4. Graph 返回或 interrupt 后更新业务 Task。
5. Worker 崩溃时通过 Task 状态、Lease、Checkpoint 和 Node Execution Record 对账恢复。

所有状态更新必须幂等；不能用分布式事务掩盖边界。

## 9. Worker 与服务重启恢复

### 9.1 Task Claim

Worker 原子领取条件：

```text
status in (queued, retry_scheduled, resuming)
and next_run_at <= now
and (lease_expires_at is null or lease_expires_at < now)
```

领取时写入 Lease 和新 `workflow_execution`。同一 Task 同时只能有一个有效 Lease。

### 9.2 崩溃恢复

Worker 重启后：

- 查询 Lease 过期但非终态的 Task。
- 检查最后一次 Execution 和 Checkpoint。
- 只有 Graph Definition 仍存在且版本一致时才恢复。
- 检查正在执行的 Node 是否允许重放。
- 非幂等副作用状态不明确时转入 `manual_review`/failed，而不是盲目重试。
- 记录 `workflow_recovery_started/completed/failed` 事件。

### 9.3 Graph 版本

Task 创建时冻结 `workflow_version`。恢复时必须取得相同版本的 Definition。部署新版本不能自动用新拓扑恢复旧 Checkpoint；旧版本必须保留到相关任务终态，或提供显式迁移工具。

## 10. Human-in-the-Loop 设计

### 10.1 审批流程

```mermaid
sequenceDiagram
    participant W as Worker/Graph
    participant A as ApprovalService
    participant CP as Checkpointer
    participant DB as Business DB
    participant U as User

    W->>A: create approval request idempotently
    A->>DB: approval=pending + approval_required event
    W->>CP: interrupt(payload)
    W->>DB: task=awaiting_approval, execution=interrupted
    U->>A: approve/reject(expected_version)
    A->>DB: durable decision + task=resuming
    W->>DB: claim resuming task
    W->>CP: Command(resume=decision)
    CP-->>W: continue graph
```

### 10.2 审批安全

- 审批查询和决策使用 `approval_id + authenticated user_id`。
- 当前没有真实角色/组织模型，V1 只能允许任务 owner 决策，不能虚构管理员角色。
- 不存在和无权限统一返回 404。
- 决策使用 `expected_version` 乐观锁。
- 同一 approval 只有一次终态决策；重复相同请求可幂等返回，冲突决策返回 409。
- 允许修改的参数由审批请求中的白名单 Schema 限制，不能提交任意 State Patch。
- 审批事件不保存密码、Token、完整 Prompt 或隐藏推理。

### 10.3 interrupt 重放与副作用

LangGraph 恢复时 interrupt 所在 Node 可能从头执行，因此：

- interrupt 前只允许执行幂等的审批记录写入。
- 审批请求使用稳定 `approval_key = workflow_id + node_name + logical_action_id` 去重。
- 真正外部写操作放在审批后的独立 Node。
- 外部写 Node 必须通过 `workflow_node_execution.idempotency_key` 先登记，再调用外部系统。
- 如果调用成功但本地结果未确认，不能自动重复非幂等操作，应进入人工核对。

## 11. Retry、Timeout、Fallback 与错误分类

错误分类：

| 类型 | 示例 | 默认处理 |
| --- | --- | --- |
| transient | 网络闪断、429、临时 503 | 指数退避 + jitter，有限重试 |
| external_service | LLM/RAG/外部数据源不可用 | 按 Provider 可重试标志；可配置 fallback |
| business_validation | 对账输入非法、数据质量失败 | 不重试，走业务分支或失败 |
| permission | 资源不属于当前用户 | 不重试，安全失败 |
| timeout | Node 或 Workflow 超时 | 仅幂等 Node 可有限重试 |
| state_conflict | Reducer 冲突、版本不一致 | 不盲目重试，记录诊断信息 |
| cancelled | 用户取消 | 不重试，进入 cancelled |
| unknown/non_recoverable | 未分类异常、定义缺失 | 失败或人工处理 |

Node Policy 至少包含：

```text
timeout_seconds
max_attempts
initial_backoff_seconds
max_backoff_seconds
jitter
retryable_error_types
fallback_node / fallback_handler
idempotency_requirement
```

现有 Provider 和 Tool 内部已经有重试。Node Policy 必须计算整体重试预算，避免 Provider 重试与 Graph Node 重试相乘形成请求风暴。

## 12. 综合对账 Workflow 目标图

```mermaid
flowchart TD
    Start([START]) --> Init[初始化任务和数据源]
    Init --> Fanout{Send: 并行采集}
    Fanout --> S1[采集 Source A]
    Fanout --> S2[采集 Source B]
    Fanout --> SN[采集 Source N]
    S1 --> Join[Reducer 聚合]
    S2 --> Join
    SN --> Join
    Join --> Clean[数据清洗]
    Clean --> Quality[数据质量检查]
    Quality --> Reconcile[数据对账]
    Reconcile --> Diff[差异识别]
    Diff --> Agent[Agent 异常分析 Adapter]
    Agent --> RAG[RAG 历史规则检索 Adapter]
    RAG --> Memory[Memory Context / Learning Adapter]
    Memory --> Risk[风险评估]
    Risk --> Route{条件路由}
    Route -->|低风险| Auto[幂等自动处理]
    Route -->|高风险| Approval[interrupt 人工审批]
    Approval -->|approve| ApprovedAction[审批后幂等处理]
    Approval -->|reject| Rejected[记录拒绝结论]
    Auto --> Report[生成结构化报告]
    ApprovedAction --> Report
    Rejected --> Report
    Report --> End([END])
```

数据采集使用 Source Adapter 接口。当前没有真实大数据源时允许使用明确标记 `data_source=mock` 的确定性 Mock Source，但 Graph、输入输出和幂等契约必须与未来真实 Adapter 一致。

Agent/RAG/Memory 不是每个 Workflow 的强制步骤，只有对账综合场景引用这些 Adapter。

## 13. 数据库变更方案

### 13.1 `workflow_task`

业务任务聚合根：

| 字段 | 类型/约束 | 用途 |
| --- | --- | --- |
| `id` | UUID PK | Workflow ID |
| `user_id` | varchar(128), index | 当前可信 owner |
| `workflow_type` | varchar(64) | Definition 名称 |
| `workflow_version` | varchar(32) | 冻结 Graph 版本 |
| `thread_id` | varchar(128), unique | 服务端生成的 Checkpoint Thread ID |
| `status` | varchar(32), check | queued/running/paused/awaiting_approval/retry_scheduled/resuming/completed/failed/cancelling/cancelled/manual_review |
| `input_payload` | JSONB | 校验后的业务输入 |
| `config_snapshot` | JSONB | 创建时冻结的非秘密配置 |
| `result_payload` | JSONB nullable | 公开结构化结果 |
| `current_node` | varchar(128) nullable | 可观测当前节点 |
| `error_code/message/type` | nullable | 安全错误摘要 |
| `retry_count` | int >= 0 | Workflow 级重试次数 |
| `row_version` | int >= 1 | 乐观锁 |
| `pause_requested_at` | timestamptz nullable | 协作式暂停请求 |
| `cancel_requested_at` | timestamptz nullable | 持久化取消请求 |
| `next_run_at` | timestamptz nullable/index | retry/resume 调度 |
| `lease_owner` | varchar nullable | Worker 身份 |
| `lease_expires_at` | timestamptz nullable/index | 崩溃接管 |
| `last_heartbeat_at` | timestamptz nullable | Worker 心跳 |
| `started_at/completed_at` | timestamptz nullable | 生命周期时间 |
| `created_at/updated_at` | timestamptz | 审计时间 |

索引：

- `(user_id, updated_at desc, id)`
- `(status, next_run_at, lease_expires_at)`
- unique `(thread_id)`

创建幂等：增加 `client_idempotency_key` 和 `request_hash`，唯一约束 `(user_id, client_idempotency_key)`；相同 key 不同 payload 返回 409。

### 13.2 `workflow_execution`

一次 start/resume/retry/recovery 对应一条：

| 字段 | 用途 |
| --- | --- |
| `id` UUID PK | Execution ID |
| `workflow_id` FK | 所属 Task |
| `parent_execution_id` nullable FK | resume/retry 来源 |
| `attempt_number` | Task 内递增尝试号 |
| `trigger_type` | start/resume/retry/recovery |
| `status` | pending/running/interrupted/completed/failed/cancelled |
| `request_id` | 触发请求关联 |
| `worker_id` | 执行 Worker |
| `start_checkpoint_id/end_checkpoint_id` | 诊断引用，不作为业务状态 |
| `current_node` | 中断/失败位置 |
| `retry_count` | 本次执行重试数 |
| `error_*` | 安全错误摘要 |
| `started_at/finished_at/created_at` | 时间 |

唯一约束 `(workflow_id, attempt_number)`。

### 13.3 `workflow_node_execution`

用于 Node 可观测性和副作用幂等：

| 字段 | 用途 |
| --- | --- |
| `id` UUID PK | Node Execution ID |
| `workflow_id/execution_id` FK | 归属 |
| `node_name` | 节点名 |
| `branch_key` nullable | Fan-out 稳定分支 ID |
| `attempt_number` | Node 重试次数 |
| `status` | running/completed/failed/skipped/unknown |
| `idempotency_key` nullable unique | 外部副作用防重 |
| `input_hash` | 不保存敏感完整输入 |
| `result_summary` | 有大小限制的安全摘要 |
| `error_*` | 错误分类 |
| `started_at/finished_at` | 耗时 |

非副作用纯计算 Node 可以按采样/配置决定是否保存详细 Node Record，但关键外部操作必须保存。

### 13.4 `workflow_approval`

| 字段 | 用途 |
| --- | --- |
| `id` UUID PK | Approval ID |
| `workflow_id/execution_id` FK | 归属 |
| `user_id` | owner 隔离冗余字段 |
| `node_name/node_execution_id` | interrupt 来源 |
| `approval_key` unique | interrupt 重放去重 |
| `status` | pending/approved/rejected/cancelled/expired |
| `request_payload` | 展示给用户的安全审批数据 |
| `allowed_changes_schema` | 可修改字段白名单/版本 |
| `decision_payload` | approve/reject 和允许的参数 |
| `decided_by` | 当前为 owner user ID |
| `reason` | 用户理由，有长度限制 |
| `version` | 乐观锁 |
| `expires_at/decided_at/created_at/updated_at` | 生命周期 |

唯一约束 `approval_key`；索引 `(user_id, status, created_at)`。

### 13.5 `workflow_event`

| 字段 | 用途 |
| --- | --- |
| `id` UUID PK | Event ID |
| `workflow_id/execution_id` | 归属 |
| `sequence` | Workflow 内严格递增游标 |
| `event_type` | 公开事件类型 |
| `node_name/node_execution_id/parent_execution_id` | 链路 |
| `request_id` | HTTP/触发请求关联 |
| `summary` | 安全摘要 |
| `event_data` JSONB | 有 Schema、脱敏和大小限制的数据 |
| `created_at` | 事件时间 |

唯一约束 `(workflow_id, sequence)`，索引 `(workflow_id, sequence)` 和 `(execution_id, created_at)`。

事件只保存公开摘要，禁止隐藏推理、凭证和未脱敏原始数据。

### 13.6 Checkpoint 表

Checkpoint 表使用官方 Saver 的表结构，不复制为 SQLAlchemy ORM 业务模型。迁移策略：

- 部署阶段执行官方兼容 setup/migration。
- 固定独立 schema。
- 备份、保留和清理策略独立于业务 Workflow Event。
- 不允许直接通过公共 API 查询这些表。

### 13.7 删除与保留

- Workflow 默认不物理删除，终态用于审计。
- Event/Checkpoint 采用配置化保留期，由后台维护任务清理。
- 清理 Checkpoint 前必须确认业务 Task 已终态且超过保留期。
- Approval 和外部副作用 Node Record 的保留期不得短于 Task 审计期。

## 14. Workflow API 设计

统一前缀：`/api/v1/workflows`。继续使用现有成功信封：

```json
{
  "request_id": "...",
  "data": {},
  "meta": {}
}
```

### 14.1 创建 Workflow

```http
POST /api/v1/workflows
Idempotency-Key: client-generated-key
```

```json
{
  "workflow_type": "reconciliation",
  "input": {
    "reconciliation_date": "2026-11-27",
    "source_ids": ["source-a", "source-b"],
    "knowledge_base_id": "optional-uuid"
  },
  "options": {
    "timeout_seconds": 1800,
    "max_fanout": 8
  }
}
```

规则：

- `workflow_version` 由服务端当前注册表决定，不允许客户端任意选择内部旧版本。
- Options 只能收紧服务端上限。
- `knowledge_base_id` 等资源在创建时按当前 `user_id` 校验。
- 返回 `202 Accepted`，任务状态为 queued。
- 同一用户相同 Idempotency-Key 和相同 payload 返回原 Task；不同 payload 返回 409。

### 14.2 查询任务

```http
GET /api/v1/workflows/{workflow_id}
```

返回 Task 摘要、当前状态、当前节点、等待审批信息、错误摘要和时间，不返回完整 Checkpoint。

### 14.3 查询结果

```http
GET /api/v1/workflows/{workflow_id}/result
```

- completed 返回结构化结果。
- 非终态返回 409 `WORKFLOW_NOT_COMPLETED`，并包含当前公开状态。
- failed/cancelled 返回稳定错误/取消摘要，不泄漏内部堆栈。

### 14.4 查询执行历史

```http
GET /api/v1/workflows/{workflow_id}/executions?limit=50&offset=0
```

返回 start/resume/retry/recovery 执行记录，不返回内部 Checkpoint Blob。

### 14.5 查询事件

```http
GET /api/v1/workflows/{workflow_id}/events?after_sequence=0&limit=100
```

使用递增 sequence 分页，可用于 SSE 断线补偿。

### 14.6 SSE 订阅

```http
GET /api/v1/workflows/{workflow_id}/events/stream?after_sequence=0
Last-Event-ID: 42
```

行为：

1. 校验 Workflow 所有权。
2. 先从数据库补发 cursor 之后的事件。
3. 再进入 live wait/poll。
4. 每个 SSE `id` 使用 sequence。
5. 周期性发送 comment heartbeat。
6. 客户端断开只结束订阅，不取消 Workflow。
7. 多个客户端维护独立 cursor，不共享 Queue 消费位置。

### 14.7 暂停

```http
POST /api/v1/workflows/{workflow_id}/pause
```

暂停是协作式操作：写入 durable pause request，正在运行的不可中断外部调用可能先完成；Graph 在安全节点边界保存 Checkpoint 后进入 paused。重复请求幂等。

### 14.8 恢复普通暂停

```http
POST /api/v1/workflows/{workflow_id}/resume
```

只允许 paused 且不存在 pending approval 的任务。接口只把 Task 标记为 resuming，由 Worker 领取后恢复；HTTP 请求本身不运行 Graph。

### 14.9 查询审批

```http
GET /api/v1/workflows/{workflow_id}/approvals?status=pending
GET /api/v1/workflow-approvals/{approval_id}
```

两个入口都必须按 authenticated user 过滤。

### 14.10 审批决策

```http
POST /api/v1/workflow-approvals/{approval_id}/decision
```

```json
{
  "expected_version": 1,
  "decision": "approved",
  "reason": "差异已核对",
  "changes": {
    "approved_limit": 1000
  }
}
```

- `changes` 只能包含 Approval 允许的字段。
- 决策事务持久化后，Task 进入 resuming。
- Worker 使用 `Command(resume=decision_payload)` 恢复。

### 14.11 取消

```http
POST /api/v1/workflows/{workflow_id}/cancel
```

- durable 写入取消请求。
- queued/paused/awaiting_approval 可直接进入 cancelled，并关闭 pending approval。
- running 先进入 cancelling，Worker 在安全边界写入 cancelled。
- 重复取消幂等。
- completed/failed 不可反向变成 cancelled。

### 14.12 可选 Definition 查询

```http
GET /api/v1/workflows/definitions
```

只返回允许用户创建的 Workflow 类型、说明和公开输入 Schema，不暴露内部 Graph 拓扑、Prompt、Handler 或 Checkpoint 信息。

## 15. Workflow SSE 事件契约

必须支持任务要求中的事件：

```text
workflow_started
node_started
node_completed
node_failed
workflow_interrupted
approval_required
workflow_resumed
workflow_completed
workflow_failed
workflow_cancelled
```

建议补充：

```text
workflow_queued
workflow_pause_requested
workflow_paused
workflow_cancel_requested
node_retry_scheduled
workflow_retry_scheduled
approval_decided
workflow_recovery_started
workflow_recovery_completed
```

统一数据结构：

```json
{
  "event_id": "uuid",
  "workflow_id": "uuid",
  "execution_id": "uuid-or-null",
  "sequence": 12,
  "type": "node_completed",
  "node_name": "risk_assessment",
  "node_execution_id": "uuid-or-null",
  "summary": "风险评估完成",
  "data": {},
  "created_at": "2026-11-27T10:00:00Z"
}
```

事件 `data` 使用 Pydantic Schema、`extra=forbid`、敏感字段递归脱敏和最大字节限制。禁止 `thought/reasoning/chain_of_thought` 等字段。

## 16. 状态机设计

主状态流：

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running
    running --> completed
    running --> failed
    running --> retry_scheduled
    retry_scheduled --> running
    running --> awaiting_approval
    awaiting_approval --> resuming
    resuming --> running
    running --> paused
    paused --> resuming
    running --> cancelling
    cancelling --> cancelled
    queued --> cancelled
    paused --> cancelled
    awaiting_approval --> cancelled
    running --> manual_review
    manual_review --> resuming
```

终态：`completed`、`failed`、`cancelled`。终态不可逆。`manual_review` 是否允许恢复取决于人工处理动作和幂等证明，不允许普通 resume 直接绕过。

业务状态更新集中在 Workflow Lifecycle Service，Graph Node 不直接随意修改 `workflow_task.status`。

## 17. 配置方案

所有配置进入现有 `Settings`，建议新增：

```text
WORKFLOW_ENABLED
WORKFLOW_DISPATCHER=in_process|postgres
WORKFLOW_CHECKPOINT_BACKEND=memory|postgres
WORKFLOW_CHECKPOINT_DATABASE_URL
WORKFLOW_CHECKPOINT_SCHEMA
WORKFLOW_MAX_CONCURRENT_TASKS
WORKFLOW_MAX_CONCURRENT_TASKS_PER_USER
WORKFLOW_MAX_FANOUT
WORKFLOW_DEFAULT_TIMEOUT_SECONDS
WORKFLOW_NODE_DEFAULT_TIMEOUT_SECONDS
WORKFLOW_MAX_RETRIES
WORKFLOW_RETRY_INITIAL_BACKOFF_SECONDS
WORKFLOW_RETRY_MAX_BACKOFF_SECONDS
WORKFLOW_RECURSION_LIMIT
WORKFLOW_STATE_MAX_BYTES
WORKFLOW_EVENT_MAX_BYTES
WORKFLOW_EVENT_PAGE_MAX_SIZE
WORKFLOW_SSE_HEARTBEAT_SECONDS
WORKFLOW_WORKER_POLL_SECONDS
WORKFLOW_WORKER_LEASE_SECONDS
WORKFLOW_APPROVAL_TTL_SECONDS
WORKFLOW_EVENT_RETENTION_DAYS
WORKFLOW_CHECKPOINT_RETENTION_DAYS
```

生产校验：

- `APP_ENV=production` 时禁止 memory checkpointer。
- 生产目标禁止只使用 in-process dispatcher。
- Checkpoint URL 使用 SecretStr/日志脱敏。
- Lease 必须大于心跳间隔并有合理上限。
- 用户请求参数不能超过部署上限。

## 18. 依赖与部署变更设计

实现阶段需要评估并固定兼容版本：

- `langgraph`
- 官方 PostgreSQL Checkpoint 包
- 官方 Checkpointer 要求的 `psycopg`/连接池依赖

不因为 LangGraph 引入完整 LangChain 抽象层；现有 `ModelRouter`、Tool 和 Message 契约继续作为项目业务边界。

Docker Compose 目标增加 `worker` 服务：

```text
api     -> FastAPI、查询、控制、SSE
worker  -> 同一镜像，运行 Workflow Worker 命令
postgres-> 业务表 + 独立 Checkpoint schema
redis   -> 限流，未来可选通知优化
ollama  -> 继续位于宿主机
```

API 和 Worker 使用同一份 Graph Definition 代码与配置，但分别创建进程级 Registry、Compiled Graph Cache 和 Checkpoint Pool。

## 19. 安全设计

1. Workflow 创建、查询、事件、结果、暂停、恢复、审批、取消全部使用认证依赖的 `user_id`。
2. Body 不允许指定 owner、tenant、thread ID、execution ID 或 checkpoint namespace。
3. Node Adapter 重新校验 Conversation/Knowledge Base 等资源所有权，不能只信创建时校验。
4. Checkpoint State 视为内部数据，不通过公共 API 原样返回。
5. RAG、Memory、Tool 输出继续视为不可信模型上下文，不能覆盖系统指令和权限。
6. Event、日志和错误只保存安全摘要，不保存隐藏推理或秘密。
7. Approval Patch 使用显式 Schema 白名单，不接受通用 JSON Patch。
8. 外部副作用使用稳定幂等键和 Node Execution Record。
9. 当前 V1 不宣称 tenant 隔离；接入可信租户 Claim 后再扩展复合归属条件。

## 20. 可观测性设计

所有 Workflow 日志和指标复用现有体系，增加：

```text
workflow_id
thread_id（仅内部日志，公共事件无需暴露）
execution_id
workflow_type/version
node_name
node_execution_id
parent_execution_id
execution_duration
retry_count
error_type
worker_id
```

指标保持低基数，不能把 workflow ID、用户 ID、Node Execution ID 作为 Prometheus Label。建议指标：

- Workflow started/completed/failed/cancelled/interrupted 总数。
- Workflow 和 Node duration histogram，Label 只使用 workflow_type/node_name/status。
- Node retry、approval pending、recovery、lease expired 总数。
- 当前 queued/running/awaiting_approval 任务 Gauge。
- SSE 连接和 backlog 补发数量。

## 21. API 与执行时序

### 21.1 创建和执行

```mermaid
sequenceDiagram
    participant C as Client
    participant API as Workflow API
    participant DB as PostgreSQL
    participant W as Worker
    participant G as Compiled Graph
    participant CP as Checkpointer

    C->>API: POST /workflows + Idempotency-Key
    API->>DB: validate resources + insert queued task/event
    API-->>C: 202 workflow_id
    W->>DB: claim task with lease
    W->>G: ainvoke(state, thread_id, runtime context)
    G->>CP: save checkpoints
    G->>DB: node/task public events
    G-->>W: result / interrupt / failure
    W->>DB: update execution and task terminal/intermediate state
```

### 21.2 SSE 重连

```mermaid
sequenceDiagram
    participant C as Client
    participant API as SSE API
    participant DB as Event Store

    C->>API: GET stream, Last-Event-ID=42
    API->>DB: query sequence > 42
    DB-->>API: backlog 43..N
    API-->>C: replay backlog
    loop live wait
        API->>DB: query sequence > N
        API-->>C: new events or heartbeat
    end
```

## 22. 兼容性要求

- 不修改现有 Chat、Tool Chat、RAG、Agent、Memory 的 URL 和响应契约。
- Workflow 使用新表，不给现有 Agent 表增加模糊的双重职责。
- 现有 `AgentTaskManager` 保持服务于 Agent API；Workflow Worker 不依赖其进程内订阅表。
- Workflow Adapter 只调用现有公开 Service/Runtime 接口；若需要增强，应增加兼容方法而不是改变旧行为。
- 原有 Docker API 启动方式仍可用；启用生产 Workflow 时才要求 Worker 服务。
- 现有 331 项测试是后续实现的回归底线。

## 23. 本阶段明确不做的内容

本报告没有：

- 安装 `langgraph` 或 Checkpointer 依赖。
- 创建 `app/workflow` 代码。
- 创建 `0010` 数据库迁移。
- 修改 `.env.example` 或 Docker Compose。
- 注册 Workflow API。
- 实现对账 Graph、Worker、HITL 或 SSE。
- 决定具体的工程迭代拆分顺序；该内容属于总指令第四步。

## 24. 方案评审结论

目标架构已经覆盖总指令第二步要求：

- 给出了 Phase 12 目标架构和运行边界。
- 给出了 Registry、Compiler、Execution Manager、Worker、Checkpointer、Node Adapter 的依赖关系。
- 给出了 Workflow Task、Execution、Node Execution、Approval、Event 和 Checkpoint 的数据库分离方案。
- 给出了创建、查询、结果、历史、SSE、暂停、恢复、审批和取消 API 契约。
- 明确了用户隔离、Graph 生命周期、并发、重启恢复、HITL 幂等和版本兼容策略。

下一步应执行总指令第三步：逐项识别现有代码可直接复用、需要 Adapter、需要兼容增强和必须新增的模块。第三步仍只做分析，不开始编码。
