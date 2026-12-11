# Phase 10.1：Agent Runtime 架构设计

> 状态：设计基线，不包含 Agent 业务代码、数据库迁移或新 API。  
> 日期：2026-11-23  
> 基线：`llm-backend-service` Phase 1—9 当前真实代码

## 1. 阶段目标和边界

本阶段只审查真实代码并设计 Phase 10，不提前实现 Phase 10.2。产物覆盖当前架构、复用能力、Runtime、Loop、ReAct、Tool、State、Planning、数据库、API、目录、依赖、安全和 12 个子阶段计划。

本阶段不创建 `app/agent` 实现、不新增表或迁移、不注册 Agent API，也不改变 Chat、Tool Chat、RAG 的运行行为。

## 2. 当前项目架构审查

### 2.1 真实技术栈与能力

| 层次 | 当前实现 | 对 Phase 10 的意义 |
| --- | --- | --- |
| Web | FastAPI，统一 `/api/v1` 路由和异常响应 | 新增薄层 `agents` Controller |
| 异步 | Python 3.12、SQLAlchemy Async | Runtime、模型和工具继续全异步 |
| LLM | `LLMProvider`、OpenAI、Local Qwen、`ModelRouter` | 必须复用，Agent 不接触 SDK 对象 |
| 模型协议 | `GenerationRequest`、`LLMResponse`、`ToolCall`、`output_items` | 已正确封装 Function Calling 关键协议 |
| Token | `TokenManager` + `LLMLogRepository` | 每次 Agent 模型调用按 Provider Usage 记账 |
| Conversation | Conversation、Message、ChatService、ContextService | 与 Agent 执行状态严格分离 |
| Tool | ToolDefinition、Registry、Executor、ToolService | 已有安全骨架，后续兼容增强 |
| RAG | 摄取、Chunk、Embedding、pgvector、Retrieval、Context、RAG、Evaluation | `knowledge_search` 复用 RAG 与 owner 校验 |
| 数据 | PostgreSQL 17 + pgvector、Redis 7.4、Alembic | PostgreSQL 保存 Task/Event |
| 工程保护 | request ID、超时、限流、并发、日志、Prometheus | Agent 再增加任务级保护 |
| 部署 | Docker Compose；Ollama 位于宿主机 | 新模块继续支持相同镜像启动 |
| 测试 | pytest 单元/集成分层 | Agent 测试不依赖真实 API Key |

当前三条主要链路：

```text
/chat      -> ChatService -> ContextService -> ModelRouter -> LLMProvider
/chat/tool -> ToolService -> ModelRouter -> Registry/Executor -> function_call_output
/rag/chat  -> RAGService -> Retrieval/Context -> ModelRouter -> Citation validation
```

### 2.2 Function Calling 的真实协议基线

现有 Provider 已完成第三方协议隔离：

- `GenerationRequest.tools` 接收后端生成的严格 Function Schema。
- `LLMResponse.tool_calls` 提供 `call_id/name/arguments`。
- `LLMResponse.output_items` 保存下一轮必须续接的 Provider 输出项。
- 工具结果以 `function_call_output` 和原始 `call_id` 回传。
- `ToolExecutor.model_output()` 输出模型可读取的成功/失败 JSON。

Agent Loop 必须复用这些类型和转换，不能重新猜测 OpenAI Responses API 或 Ollama 兼容格式。

### 2.3 当前 Tool 能力与缺口

已有：注册/注销/查询、唯一名称、严格 Pydantic Schema、配置白名单、用户限制、JSON/参数校验、单工具超时、异常归一化、多工具并发、顺序保持和原始 call ID 关联。

缺少：副作用与幂等元数据、动态权限策略、执行耗时、结果摘要、敏感字段脱敏、结果大小限制、工具并发上限、数据库 Session 隔离、任务/步骤/request ID 上下文和可恢复错误分类。

### 2.4 当前实现与任务描述的差异

| 期望 | 当前真实状态 | 调整方案 |
| --- | --- | --- |
| 完整 Agent Runtime | 尚无 | 新增独立 Agent 领域层 |
| Tool Registry/Executor | 已有基础实现 | 10.5/10.6 兼容增强，不复制一套 |
| ReAct/Planner/Multi-step | 尚无 | 10.4/10.8/10.9 实现 |
| Task/Event/取消 | 尚无 | 10.2 定义领域状态，10.10 持久化，10.11 暴露 API |
| 订单业务 Service/Repository | 三个工具直接生成确定性模拟值 | 10.7 引入明确的 `MockOrderRepository`，返回 `data_source=mock` |
| `knowledge_search` | 尚无 | 通过 RAG Service Adapter 实现 |
| 生产认证 | 仅非 production 的 `X-User-ID` 开发机制 | 保持事实说明，生产必须接 IdP |
| 任务恢复/跨进程取消 | 尚无 | V1 安全保存/读取，不承诺自动恢复或分布式调度 |

## 3. Phase 1—9 可复用清单

直接复用：

- `LLMProvider`、OpenAI/LocalQwen Provider、`GenerationRequest`、`LLMResponse`。
- `ModelRouter`，新增 `agent`/`agent_planner` 场景路由即可。
- `TokenManager` 和 LLM 请求日志。
- `ToolCall`、`output_items`、Registry/Executor 基础实现。
- `RAGService`、Retrieval、知识库 owner 校验和来源引用。
- `Settings`、`AppError`、全局异常、request ID、结构化日志和 Metrics。
- SQLAlchemy Async、Repository、Alembic、FastAPI Depends。
- Docker Compose、PostgreSQL、Redis 和 SSE 编码模式。

只复用概念而不耦合：

- ChatService 的 Conversation History 可作为可选上下文，但 Agent 事件不写入普通 Message。
- ToolService 保持 `/chat/tool` 行为，只作为协议与回归基线；Agent Runtime 不继承它。
- Agent Tool Adapter 调用 RAG 公开服务，不直接拼接 SQL 或绕过 owner 校验。

## 4. Agent Runtime 总体架构

```mermaid
flowchart TB
    Client[HTTP / SSE Client] --> API[Agent API]
    API --> Runtime[AgentRuntime Facade]
    Runtime --> Controller[ExecutionController]
    Controller --> Executor[AgentExecutor]
    Executor --> Strategy[ReActStrategy]
    Executor --> Planner[Planner / PlanExecutor]
    Executor --> Prompt[PromptManager]
    Executor --> Router[Existing ModelRouter]
    Router --> Provider[Existing LLMProvider]
    Executor --> Registry[Enhanced ToolRegistry]
    Executor --> ToolExecutor[Enhanced ToolExecutor]
    ToolExecutor --> Order[Order Tools]
    ToolExecutor --> RAGTool[Knowledge Search Tool]
    RAGTool --> RAG[Existing RAGService]
    Executor --> StateMachine[AgentStateMachine]
    StateMachine --> Events[EventManager]
    Events --> Store[Task/Event Repository]
    Events --> SSE[Event Stream]
    Executor --> Token[Existing TokenManager]
```

| 组件 | 唯一职责 |
| --- | --- |
| `BaseAgent` | 声明 Agent 的 Prompt、允许工具和默认配置 |
| `AgentRuntime` | 应用入口，创建上下文并委托执行 |
| `AgentExecutor` | 运行受控 Agent Loop，判断 final/tool calls |
| `ExecutionController` | 总超时、取消、有限重试和活动任务生命周期 |
| `ReActStrategy` | 构造行动提示并解释响应类型，不执行工具 |
| `PromptManager` | 组合任务、计划、Observation 和系统规则 |
| `AgentStateMachine` | 状态转移的唯一入口并同步生成事件 |
| `EventManager` | 事件序号、持久化、脱敏和实时分发 |
| `Planner` | 生成并验证有限结构化计划 |
| `PlanExecutor` | 依赖/条件调度，不复制 Tool 安全逻辑 |
| `ResultHandler` | 组装最终答案、Usage、来源和公开错误 |

## 5. Agent Loop 时序图

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant R as AgentRuntime
    participant EC as ExecutionController
    participant AE as AgentExecutor
    participant SM as StateMachine/EventManager
    participant L as ModelRouter/Provider
    participant TR as ToolRegistry
    participant TE as ToolExecutor

    C->>R: run(input, user_context, config)
    R->>SM: create/start state
    R->>EC: execute under deadline/cancel token
    EC->>AE: run loop
    loop current_step < max_steps
        AE->>EC: check timeout/cancel/limits
        AE->>TR: schemas(user context + allowlist)
        AE->>L: generate(GenerationRequest)
        L-->>AE: text + tool_calls + output_items
        alt has tool calls
            AE->>SM: record selected calls
            AE->>TE: execute_many with trusted context
            TE-->>AE: results preserving call_id
            AE->>SM: record results/events
            Note over AE: append output_items then function_call_output
        else non-empty final text
            AE->>SM: complete(final_answer)
            AE-->>EC: AgentResult
        else empty/invalid response
            AE->>SM: fail(PROVIDER_EMPTY_RESPONSE)
        end
    end
    EC-->>R: terminal result
    R-->>C: response or terminal SSE event
```

规则：每处理一次模型决策递增 step；执行本轮工具前预检查调用总数；多个工具只有声明独立且资源隔离时才并发；空文本且无工具不是成功；`CancelledError` 传播到 Controller 做统一清理。

## 6. ReAct 流程

```mermaid
flowchart TD
    A[用户任务] --> B[构建受控 Prompt]
    B --> C[模型选择下一行动]
    C -->|Function Calls| D[权限/参数/限制检查]
    D --> E[Tool Executor]
    E --> F[结构化 Observation]
    F --> G[更新 State 和事件摘要]
    G --> B
    C -->|Final Answer| H[校验并完成]
    C -->|空或非法| I[失败或有限重试]
```

Prompt 要求模型需要事实时选工具、不得虚构结果、只根据 Observation 得出结论、信息充足时返回最终答案。系统不要求也不保存完整 Thought/隐藏思维链；事件只包含步骤、工具、校验后的参数摘要、结果摘要、耗时和状态。

## 7. Tool Registry 与 Executor 设计

### 7.1 兼容增强

不在 `app/agent` 复制 Registry。现有 `ToolDefinition` 增加可选元数据：

```text
name, description, arguments_model, handler
permission_policy
side_effect: read_only | idempotent_write | non_idempotent_write
retry_policy
concurrency_safe
timeout_seconds
max_result_bytes
sensitive_fields
```

`ToolSchemaBuilder` 仅向模型导出 `name/description/parameters/strict`，绝不暴露 handler、权限对象、数据库连接或内部策略。

可信 `ToolExecutionContext` 由后端创建，包含 `user_id/task_id/request_id/conversation_id/current_step/cancellation_token` 和服务依赖。模型可以提供 `knowledge_base_id`，但最终访问必须用可信 `user_id` 再做 owner 校验。

### 7.2 执行管线

```text
resolve registered tool
 -> server allowlist + dynamic permission
 -> JSON object + Pydantic extra=forbid
 -> call/step/global limits
 -> side-effect/retry policy
 -> semaphore/concurrency decision
 -> per-call timeout
 -> isolated execution
 -> normalize/redact/size limit
 -> ToolExecutionResult
```

目标结果字段：`tool_call_id`、`tool_name`、`success`、`data`、`error{code,message,retryable}`、`execution_time_ms`、`result_summary`。

SQLAlchemy `AsyncSession` 不允许多个任务并发共享。纯计算且声明安全的工具可以并发；数据库/RAG 工具应使用每调用独立 Session，做不到时必须顺序执行。部分失败分别转换为标准结果，不能让一个工具异常丢失其他成功结果。

## 8. Agent State 数据结构

Phase 10.2 使用 Pydantic v2、JSON 可序列化、不可变快照与状态机方法：

```text
AgentConfig
├── max_steps / max_tool_calls / timeout_seconds / max_retries
├── enable_planning / enable_streaming
└── model / temperature(optional and capability-aware)

AgentState
├── task_id / user_id / conversation_id(optional) / original_input
├── messages / current_step / tool_call_count
├── execution_status / tool_results / execution_events
├── plan(optional) / aggregate_usage
├── final_answer / error
└── created_at / updated_at
```

状态流转：

```text
pending -> running -> completed
                   -> failed
                   -> cancelled
```

终态不可逆。只有 `AgentStateMachine.start/record_model_step/record_tool_results/complete/fail/cancel` 可以返回新快照和对应事件，其他模块不能随意改 State。

必须区分：

- `AgentContext`：任务、可选会话摘要、可用工具、业务约束。
- `AgentExecutionContext`：配置、request ID、服务依赖、取消令牌、deadline。
- Conversation History：跨请求的用户会话消息。
- Agent State：单任务步骤、观察、计划、事件和终态。

本阶段不把长期 Memory 混入 State。

`AgentEvent` 统一携带 event/task/request ID、type、sequence、step、timestamp、summary 和可选 tool call/name/data。至少支持 started、thinking（无思维文本）、step started/completed、tool started/completed/failed、plan created/step completed、completed/failed/cancelled。

## 9. Planner 与 PlanExecutor

```text
AgentPlan { goal, version, steps }
PlanStep {
  id, description,
  status: pending|ready|running|completed|skipped|failed,
  dependencies, condition, max_retries, attempts, result_summary
}
```

Planner 使用 Provider 的结构化输出能力和 Pydantic 二次校验。校验步骤数/长度上限、ID 唯一、依赖存在、无自依赖/环。计划不能包含 Python、SQL 或任意代码，工具意向也不等于授权。

Condition 只允许有限声明式结构：`source_step + field + operator(eq/ne/gt/gte/lt/lte/exists) + literal`，不接受表达式字符串。

PlanExecutor 负责 DAG 拓扑顺序、条件和步骤状态，动作仍交给 AgentExecutor/ToolExecutor。重新规划有次数上限，保留版本；已完成的副作用步骤不可自动重放。

## 10. 数据库 ER 设计

只在 Phase 10.10 实施：

```mermaid
erDiagram
    CONVERSATION ||--o{ MESSAGE : contains
    CONVERSATION o|--o{ AGENT_TASK : contextualizes
    AGENT_TASK ||--o{ AGENT_EXECUTION_EVENT : records
    CONVERSATION o|--o{ LLM_REQUEST_LOG : accounts

    AGENT_TASK {
        uuid id PK
        string user_id
        uuid conversation_id FK_nullable
        text goal
        string status
        int current_step
        int tool_call_count
        jsonb config_snapshot
        jsonb state_snapshot
        text final_answer_nullable
        string error_code_nullable
        text error_message_nullable
        timestamp cancel_requested_at_nullable
        timestamp created_at
        timestamp updated_at
    }
    AGENT_EXECUTION_EVENT {
        uuid id PK
        uuid task_id FK
        bigint sequence
        string request_id
        string event_type
        int step_number_nullable
        string tool_call_id_nullable
        string tool_name_nullable
        jsonb event_data
        timestamp created_at
    }
```

索引/约束：Task `(user_id, updated_at)`；Event `(task_id, sequence)` 唯一；Task 删除级联 Event；Conversation 删除对 Task `SET NULL`；status/计数 Check Constraint；JSON 写入前脱敏和限长；关键状态与事件同事务提交。

State snapshot 用于查询审计，不代表可以重放。V1 默认不自动恢复未完成任务；只有工具副作用、幂等键和消息恢复语义完备后才开放。

## 11. API 设计

```text
POST /api/v1/agents/run
POST /api/v1/agents/run/stream
GET  /api/v1/agents/tasks/{task_id}
GET  /api/v1/agents/tasks/{task_id}/events?after_sequence=0&limit=100
POST /api/v1/agents/tasks/{task_id}/cancel
```

Run 请求包含 input、可选 conversation/knowledge base、planning、model/temperature 和可选上限。客户端上限只能收紧服务器上限。Run 返回终态 `AgentResult`；Stream 返回带 `task_id/request_id/type/sequence/step/timestamp` 的 SSE。

SSE 断开不等同成功、失败或取消；底层任务必须独立完成清理和终态保存。任务查询不存在或不属于用户统一返回 404。Events 有界分页。Cancel 幂等，先持久化 cancel request，再通知活动令牌；Loop 在模型/工具前后和步骤边界检查。

公开 `AgentResult` 包含 task/status/final answer/model/聚合 Usage/步数/工具次数/公开事件摘要/引用/标准错误，不包含内部 Prompt、隐藏思维、密钥、数据库详情或原始敏感结果。

## 12. 模块目录设计

```text
app/
├── agent/
│   ├── core/{config,state,events,context,result}.py
│   ├── runtime/{base,runtime,executor,controller,result_handler}.py
│   ├── strategies/react.py
│   ├── prompts/manager.py
│   ├── planning/{models,planner,validator,executor}.py
│   ├── persistence/service.py
│   └── factory.py
├── api/v1/agents.py
├── schemas/agent.py
├── models/{agent_task,agent_execution_event}.py
├── repositories/{agent_task_repository,agent_event_repository}.py
└── tools/
    ├── registry.py          # 增强，不复制
    ├── executor.py          # 增强，不复制
    ├── policies.py
    └── business/{order_tools,knowledge_search}.py

tests/
├── unit/agent/
├── unit/tools/
└── integration/{test_agent_api,test_agent_persistence,test_agent_rag_tool}.py
```

## 13. 模块依赖关系

```mermaid
flowchart LR
    API[api/agents] --> Runtime[agent/runtime]
    Runtime --> Core[agent/core]
    Runtime --> Strategy[agent/strategies]
    Runtime --> Planning[agent/planning]
    Runtime --> Tools[tools]
    Runtime --> LLM[llm abstractions]
    Runtime --> Persist[agent/persistence]
    Persist --> Repo[repositories]
    Repo --> Models[models]
    Tools --> Business[business tools]
    Business --> RAG[rag/service]
    LLM --> Token[token_manager]
```

依赖规则：Core 不依赖 FastAPI/SQLAlchemy/SDK；API 只认证、校验、注入和编码；Runtime 依赖抽象；Persistence 隔离 ORM；Business Tool 可依赖 Service，Service 不反向依赖 Agent；LLM 基础层不依赖 Agent；所有工具动作唯一入口是 ToolExecutor。

## 14. 安全设计

| 风险 | 控制 |
| --- | --- |
| 无限循环/调用爆炸 | max steps、max tool calls，每轮执行前预检查 |
| 执行卡死 | Agent 总 deadline + 单工具 timeout |
| 并发过高 | Tool semaphore + Provider semaphore + HTTP 并发保护 |
| 未授权工具 | 服务端 allowlist 与动态权限取交集 |
| 参数/代码/SQL 注入 | JSON object、Pydantic `extra=forbid`、业务约束；绝不执行模型代码/SQL |
| 知识库越权 | 后端可信 user ID + Repository/RAG owner 校验 |
| Prompt Injection | 文档/工具结果视为不可信 Observation，不可修改权限或注册工具 |
| 敏感泄露 | 错误映射、字段脱敏、事件/日志/结果大小限制 |
| Mock 冒充真实数据 | `MockOrderRepository` 明确命名并输出 `data_source=mock` |
| 盲目重试 | 仅 retryable 且只读/幂等动作；权限/参数错误不重试 |
| 重复副作用 | 声明 side effect/idempotency；非幂等默认不自动重试/恢复 |
| 部分失败 | 每 call 独立标准结果，保留其他成功结果 |
| 取消与断线 | 持久化取消请求 + 取消令牌；SSE 断线不冒充终态 |
| 状态篡改 | StateMachine 唯一写入口，终态不可逆 |

Temperature 只在模型能力支持时传入；默认 `None`，不能强行发送。

V1 活动取消令牌是进程内能力；单进程 Docker 可取消本进程任务。多 Worker/多副本不能虚构为可靠跨进程取消，后续需 Redis Stream/PubSub 或任务队列。数据库 `cancel_requested_at` 可跨进程读取，但不是完整分布式调度器。

## 15. 十二个子阶段计划

1. **10.1 架构设计**：审查真实代码，产出本设计，不写业务代码。
2. **10.2 Core/State**：Pydantic Config/State/Event/Result/Context、状态机、序列化和测试。
3. **10.3 Runtime/Loop**：BaseAgent、Runtime、Executor、Controller；普通/单工具/多工具/连续工具、限制、超时、取消测试。
4. **10.4 ReAct**：PromptManager、ReActStrategy；动态行动与 Observation，不暴露思维链。
5. **10.5 Registry**：兼容增强 Definition/Registry/SchemaBuilder、动态权限和元数据，保证 `/chat/tool` 回归。
6. **10.6 Executor**：策略、耗时、脱敏、大小、并发、Session 隔离、部分失败和错误分类。
7. **10.7 业务工具**：明确 MockOrderRepository、异常数量、RAG `knowledge_search`、来源和权限测试。
8. **10.8 Planning**：结构化 Planner、DAG/条件校验和有限重规划。
9. **10.9 Multi-step**：依赖、顺序、条件、失败策略和汇总，动作仍走 ToolExecutor。
10. **10.10 持久化**：ORM、Repository、Alembic、Task/Event、owner 隔离和取消请求；不自动恢复。
11. **10.11 API/SSE**：run/stream/task/events/cancel、request ID、资源清理、指标和 Docker 配置。
12. **10.12 综合验收**：原有+新增测试、迁移、Docker、真实 Ollama、正常/RAG/限制/超时/取消/SSE 场景。

## 16. 技术取舍

- 自研受控 Runtime，不引入 LangChain/LangGraph/LlamaIndex，避免隐藏状态和权限旁路。
- 复用现有 Provider 协议与 Tool 组件，不复制易漂移的 Function Calling 实现。
- 不可变 State 快照 + StateMachine 便于序列化、审计和测试。
- PostgreSQL 是任务审计事实来源；Redis 只用于协调/缓存，不是唯一状态源。
- Agent State 与 Conversation 分离；本阶段不实现长期 Memory。
- 默认不恢复未完成任务，安全优先于表面的自动恢复。
- Planning 是有上限的声明式 DAG，不是可执行代码。
- 工具并发默认保守，只有资源隔离且明确安全时才并发。

## 17. 已知问题

- 订单数据目前是确定性模拟值，没有真实订单数据库。
- 当前身份机制不是生产认证。
- 当前 Reranker 明确为 NoOp。
- Ollama 对并行工具和结构化输出的兼容性要在最终阶段实机验收。
- V1 不实现跨机器 Worker、可靠队列、分布式锁或 exactly-once。
- V1 不实现长期 Memory，也不自动恢复崩溃前执行。
- SSE 实时跨进程广播需要后续基础设施。
- 当前 HTTP timeout 只豁免 `/chat/stream`；实现 Agent SSE 时需纳入正确流式策略，而任务总超时仍由 Controller 控制。

## 18. Phase 10.1 验收清单

- [x] 阅读任务、README、依赖、Docker、目录、Provider、Function Calling、Chat、RAG、Tool、ORM、迁移和测试。
- [x] 输出当前架构审查与不一致项。
- [x] 输出 Phase 1—9 复用清单。
- [x] 输出 Runtime 架构图、Loop 时序图、ReAct 流程图。
- [x] 输出 Registry/Executor、State、Planner/PlanExecutor 设计。
- [x] 输出 ER、API、目录、依赖和安全设计。
- [x] 输出 12 个子阶段计划、技术取舍和已知问题。
- [x] 未进入 Phase 10.2，未新增 Agent 业务代码或迁移。

## 19. 结论

当前项目已具备实现 Agent Runtime 的三个关键基础：Provider 无关的 Function Calling 协议、受控 Tool Registry/Executor 骨架、带权限与来源的 RAG 服务。Phase 10 应在其上增加独立 Agent 领域层，补齐状态机、循环控制、ReAct、Planning、事件、持久化和 API，而不是重写已有能力。

下一步仅在用户确认后进入 **Phase 10.2：Agent Core 与 Agent State**。
