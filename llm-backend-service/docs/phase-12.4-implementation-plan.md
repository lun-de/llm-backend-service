# Phase 12.4：工程实施顺序与验收计划

> 日期：2026-11-27  
> 状态：总指令第四步完成；后续严格按本顺序实施

## 1. 实施原则

每个迭代都执行：

```text
设计确认
 -> 实现代码
 -> 定向测试
 -> 全量回归
 -> 文档和实施报告
```

数据库和 API 不先于 Core 契约；生产 Checkpoint/Worker 不先于可测试的内存 Engine；综合业务图不先于 Reducer、可靠性和 HITL。

## 2. 迭代拆分

### Phase 12.5：LangGraph Core 与内存执行引擎

范围：

- 引入 LangGraph 核心依赖。
- Base State、Reducer、Runtime Context。
- Graph Definition、Registry、Compiler、Engine。
- 内存 Checkpointer。
- 一个最小 Graph 验证 invoke、stream、条件路由和编译复用。

验收：Registry 冲突/未知图、State 传递、Reducer、invoke/stream、并发 thread 隔离；原测试通过。

### Phase 12.6：业务持久化与事件

范围：

- Workflow ORM、迁移 `0010`。
- Task/Execution/Node Execution/Event Repository。
- 业务状态机和事件 sequence。
- 用户隔离、乐观锁、创建幂等。

验收：CRUD、状态迁移、并发事件序号、不同用户不可见、迁移升级/回滚；原测试通过。

### Phase 12.7：PostgreSQL Checkpoint、Dispatcher 与 Worker

范围：

- 官方 PostgreSQL Checkpointer Adapter。
- In-Process Dispatcher。
- PostgreSQL Claim/Lease Worker。
- Worker 心跳、接管、重启恢复和版本门禁。
- Docker Worker 服务。

验收：Checkpoint 保存/加载、独立 thread、服务对象重建后恢复、单任务单 Lease；原测试通过。

### Phase 12.8：高级编排与可靠性

范围：

- Conditional Edge、Command、Send。
- Fan-out/Fan-in 和确定性 Reducer。
- Node Timeout、RetryPolicy、指数退避、Fallback。
- 错误分类和 Node 幂等记录。

验收：并行聚合、冲突拒绝、瞬时错误有限重试、永久错误不重试、超时、Fallback、取消；原测试通过。

### Phase 12.9：Human-in-the-Loop

范围：

- Approval 模型/Repository/Service。
- `interrupt()` 和 `Command(resume=...)`。
- approve/reject/参数白名单。
- 权限、乐观锁、重复审批和副作用防重。

验收：触发暂停、批准、拒绝、修改参数、恢复、重复决策冲突、Node 重放不重复外部操作；原测试通过。

### Phase 12.10：现有能力 Adapter 与综合对账 Graph

范围：

- LLM、Agent、Tool、RAG、Memory、Conversation Adapter。
- Subgraph、父子 State、Supervisor/Agent 混合编排。
- 企业数据对账 Workflow。
- 明确 Mock 数据源和未来真实数据源接口。

验收：并行采集、质量检查、差异分析、Agent、RAG、Memory、风险路由、低风险处理、高风险审批、报告；原测试通过。

### Phase 12.11：FastAPI、SSE 与控制面

范围：

- 创建、状态、结果、历史、事件 API。
- SSE backlog/live/heartbeat/Last-Event-ID。
- 暂停、恢复、审批、取消。
- 多订阅者和断开不取消任务。
- Workflow 指标和安全日志。

验收：API 契约、用户隔离、断线重连、事件补偿、多客户端、取消和错误信封；原测试通过。

### Phase 12.12：生产验收与最终交付

范围：

- 全量单元/集成/E2E。
- PostgreSQL Checkpoint 和 Docker Worker 实机验收。
- Ollama Qwen、RAG、Memory 综合验证。
- 重启恢复、HITL、取消和 SSE 重连演练。
- README、架构、API 和最终验收报告。

验收：原有功能无退化，新增 Workflow 场景通过，不虚构任何实机结果。

## 3. 依赖顺序

```mermaid
flowchart LR
    P125[12.5 Core] --> P126[12.6 Persistence]
    P126 --> P127[12.7 Checkpoint/Worker]
    P127 --> P128[12.8 Reliability]
    P128 --> P129[12.9 HITL]
    P129 --> P1210[12.10 Adapters/Graph]
    P1210 --> P1211[12.11 API/SSE]
    P1211 --> P1212[12.12 Final]
```

## 4. 回归基线

开始编码前基线：`331 passed`。每个迭代必须运行定向测试和完整 pytest。涉及 PostgreSQL 官方 Checkpointer、pgvector、Docker、Ollama 的能力必须额外实机验证，SQLite 结果不能替代生产依赖验收。

## 5. 风险控制

- 优先添加新模块，避免大规模重构现有模块。
- 每次迁移保持可回滚。
- 每个 Graph 使用版本，旧 Checkpoint 不自动套用新拓扑。
- 非幂等外部动作在恢复能力前不得自动重放。
- 生产配置禁止内存 Checkpoint 和仅进程内调度。
- 如果官方 Checkpointer 与现有 PostgreSQL 驱动契约不兼容，暂停该迭代并记录真实阻塞，不自制假 Checkpoint 冒充。

