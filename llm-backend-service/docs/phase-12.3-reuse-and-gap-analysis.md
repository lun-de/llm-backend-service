# Phase 12.3：代码复用、适配与新增模块分析

> 日期：2026-11-27  
> 阶段边界：只完成总指令第三步，不修改运行代码

## 1. 分类标准

- **直接复用**：现有公开契约已经满足 Workflow Node 调用需求。
- **Adapter 复用**：能力完整，但需要把 LangGraph State/Runtime Context 翻译为现有 Service 契约。
- **兼容增强**：保留旧行为和 API，只增加可选接口或工程能力。
- **必须新增**：当前项目没有对应概念，不能错误复用其他领域对象。

## 2. 直接复用

| 现有模块 | 复用能力 | 约束 |
| --- | --- | --- |
| `app.llm.ModelRouter` | 场景模型选择、Provider 隔离、非流式 fallback | Node 不直接创建 SDK Client |
| `GenerationRequest/LLMResponse` | 统一模型输入输出、Tool Calls、Usage | 不创建第二套 LLM DTO |
| `ToolRegistry` | 注册、Schema、用户可见工具过滤 | Registry 在启动后只读 |
| `ToolExecutor` | 权限、参数校验、超时、并发、脱敏、大小限制 | Runtime Context 必须由后端构造 |
| `EmbeddingService` | 512 维 Qwen Embedding | 继续固定维度并复用并发限制 |
| `ContextService` | 对话 Token Budget 和完整轮次裁剪 | 只用于 Conversation 上下文 |
| `RAGContextBuilder/RAGPromptBuilder` | 不可信来源隔离、去重、预算、引用 | Workflow 不复制 Prompt 逻辑 |
| `Settings/AppError` | 集中配置和安全公共错误 | 新配置继续使用 Pydantic 校验 |
| `get_current_user_id` | 当前 user scope 身份入口 | 不虚构 tenant/role |
| SQLAlchemy/Alembic | 业务表、事务和迁移 | Checkpointer 使用自己的连接池 |
| JSON Logging/Metrics | request ID、结构化日志、Prometheus | 新标签保持低基数 |

## 3. 通过 Adapter 复用

| Adapter | 现有入口 | 转换职责 |
| --- | --- | --- |
| `LLMNodeAdapter` | `ModelRouter.generate/stream` | Node 输入转 `GenerationRequest`，输出转 JSON State Patch |
| `AgentNodeAdapter` | `AgentRuntime.run` | 创建独立 Agent task/context，提取公开结果和引用 |
| `ToolNodeAdapter` | `ToolExecutor.execute/execute_many` | 从可信 Runtime Context 创建 `ToolExecutionContext` |
| `RAGNodeAdapter` | `RetrievalService/RAGService` | 为每个调用创建独立 Session，继续 owner 校验 |
| `MemoryNodeAdapter` | `MemoryRetriever/MemoryManager` | 检索/写入与 Graph State 分离 |
| `ConversationAdapter` | `ConversationService/ContextService` | 校验会话归属并读取有限上下文 |

Adapter 不拥有事务策略之外的业务规则，也不在 Graph Node 中复制现有 Service 实现。

## 4. 需要兼容增强

| 模块 | 增强内容 | 兼容原则 |
| --- | --- | --- |
| `create_app` 生命周期 | 初始化/关闭 Workflow Runtime、Dispatcher、Checkpoint Pool | 未启用 Workflow 时原路径不变 |
| `Settings` | Workflow/Worker/Checkpoint/Retry/SSE 上限 | 默认开发配置可本地运行，生产禁止内存后端 |
| `MetricsRegistry` | Workflow/Node/Approval/Recovery 指标 | 不使用用户 ID、任务 ID作 Label |
| 日志字段 | workflow/execution/node/worker 上下文 | 继续递归脱敏 |
| Docker Compose | 增加可选 Worker 进程和 Checkpoint 配置 | API/PostgreSQL/Redis/Ollama 现状不破坏 |
| Tool/Service 工厂 | 允许 Runtime Context 按 Session 构造依赖 | 保留旧的 `lru_cache` 调用方 |
| 测试 Fixtures | LangGraph 内存 Saver、Workflow DB/Dispatcher Fixture | 原有 Fixture 不改变语义 |

## 5. 必须新增

### 5.1 Workflow Core

- `BaseWorkflowState` 和业务扩展 State。
- 并行安全 Reducer。
- Workflow/Execution/Approval/Event 枚举与 Schema。
- Workflow 错误分类和公开错误映射。
- 非持久化 `WorkflowRuntimeContext`。

### 5.2 Engine

- Graph Definition/Registry。
- Graph Builder 协议。
- Graph Compiler 和进程级编译缓存。
- Execution Manager。
- Workflow 生命周期协调器。

### 5.3 Persistence

- `workflow_task`。
- `workflow_execution`。
- `workflow_node_execution`。
- `workflow_approval`。
- `workflow_event`。
- Repository/Service。
- 官方 PostgreSQL Checkpointer Adapter。

### 5.4 Reliability and Worker

- PostgreSQL Claim/Lease Worker。
- In-Process 开发 Dispatcher。
- Node Retry/Timeout/Fallback Policy。
- 外部副作用幂等门禁。
- 崩溃恢复和 Graph 版本校验。

### 5.5 HITL and Events

- `interrupt()` 审批节点。
- `Command(resume=...)` 恢复。
- 审批权限、乐观锁、重复决策防护。
- Workflow Event Store。
- SSE backlog/live/heartbeat/reconnect。

### 5.6 Workflow Definitions

- 企业数据对账 Graph。
- 并行采集、Reducer、条件路由。
- Agent/RAG/Memory Adapter 节点。
- 风险路由、审批、幂等处理和报告。

## 6. 明确禁止的复用

- 不把 `agent_task` 政名或扩字段后当作 `workflow_task`。
- 不把 `agent_task.state_payload` 当作 LangGraph Checkpoint。
- 不把 Agent SSE Queue 当作 Workflow 跨进程事件总线。
- 不把 Conversation History 当作 Workflow State。
- 不把 Memory 当作 Graph State。
- 不让 LangGraph Node 直接访问 OpenAI/Ollama SDK。
- 不让 Fan-out 分支共享请求级 `AsyncSession`。
- 不用客户端提交的 `user_id/tenant_id/thread_id` 做权限事实。

## 7. 结论

现有系统可完整保留 LLM、Agent、Tool、RAG、Memory 和 Conversation 业务能力。Phase 12 的新增工作集中在编排、状态持久化、Worker、审批、事件和适配层，不需要重写 Phase 1—11。

