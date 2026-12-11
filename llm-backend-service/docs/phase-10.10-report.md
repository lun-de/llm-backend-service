# Phase 10.10：Agent State 持久化实施报告

## 1. 本阶段结论

Phase 10.10 已完成 Agent 任务状态与执行事件的 PostgreSQL 持久化，包括任务创建、状态更新、结果读取、事件追加、用户隔离、取消状态、安全大小限制、敏感字段脱敏、旧快照保护和恢复执行门禁。

新增 Alembic 迁移 `0006_agent_state`，并已实际应用到本地 Docker PostgreSQL。当前数据库中存在：

- `agent_task`
- `agent_execution_event`

本阶段只提供持久化领域能力，不新增 Agent HTTP API 或 SSE；它们属于 Phase 10.11。

## 2. 数据模型

### 2.1 `agent_task`

任务表保存面向查询的摘要字段：

- `id`、`user_id`、`conversation_id`
- `goal`、`status`、`current_step`、`tool_call_count`
- `final_answer`
- `error_code`、`error_message`、`error_retryable`
- `input_tokens`、`output_tokens`、`total_tokens`
- `created_at`、`updated_at`
- `resume_allowed`
- `state_payload`

`state_payload` 保存经过脱敏和大小限制的完整 AgentState 快照，但不重复保存事件数组。这样既可以快速查询任务摘要，也可以联合事件表精确重建领域 State。

任务状态有数据库 Check Constraint，只允许：

- `pending`
- `running`
- `completed`
- `failed`
- `cancelled`

### 2.2 `agent_execution_event`

事件表保存：

- `id`、`task_id`、`request_id`
- `event_type`、`sequence`、`step_number`
- `tool_call_id`、`tool_name`
- `summary`、`event_data`
- `created_at`

数据库使用 `(task_id, sequence)` 唯一约束，事件只能按顺序追加，不能改写已有历史。事件通过外键关联任务，删除任务时级联删除事件。

## 3. Repository 规则

`AgentStateRepository` 负责数据库访问，但不自行 commit：

- `save()`：新增或更新任务摘要与 State 快照，只追加尚未持久化的事件。
- `get_for_user()`：通过 `task_id + user_id` 查询任务。
- `get_state_for_user()`：读取任务快照和事件，重建并重新校验完整 AgentState。
- `list_events_for_user()`：join `agent_task` 校验用户归属后返回事件。
- `list_for_user()`：按用户和更新时间分页查询任务。

安全不变量：

- 任务所有者不能改变。
- 旧 `updated_at` 快照不能覆盖较新状态。
- 已持久化事件不能删除、换 ID、换 sequence 或重写。
- completed、failed、cancelled 终态不能再被另一份快照修改。
- 重复保存同一快照是幂等操作，不会重复插入事件。

## 4. Service 与事务边界

`AgentStatePersistenceService` 是事务所有者：

- 任务摘要、State 快照和新增事件在一次 commit 中提交。
- 任意编码、事件或数据库失败都会 rollback。
- 不会出现任务状态已更新、但事件只写入一半的情况。
- 提供 `persist()`、`get_task()`、`get_state()`、`list_events()`、`cancel()` 和 `load_for_resume()`。

`cancel()` 只允许 pending 或 running 状态转换到 cancelled；终态任务拒绝重复取消。

“不存在”和“属于其他用户”在 Repository 查询结果上均表现为 `None` 或空事件列表，防止通过任务 ID 枚举其他用户数据。

## 5. Runtime 持久化集成

`AgentRuntime.run()` 新增可选 `state_sink`：

```python
await runtime.run(
    context=context,
    state_sink=persistence_service.persist,
)
```

启用后：

1. Controller 在开始模型执行前持久化 running 快照。
2. 正常完成后持久化 completed 终态及全部事件。
3. 超时后持久化 failed 终态。
4. 主动取消后持久化 cancelled 终态。
5. 首次持久化失败时不会继续运行一个没有任务记录的 Agent。

`state_sink` 默认是 `None`，因此现有 ReAct、Planning、Chat 和测试调用方行为不变。Phase 10.11 的 Agent Service 可以注入 PersistenceService，而 Controller 不依赖 SQLAlchemy。

## 6. 脱敏和大小限制

`AgentStateCodec` 在数据库边界进行第二层防御：

- State 快照最大 `1 MiB`。
- 单个事件 `event_data` 最大 `16 KiB`。
- 递归脱敏 `authorization`、`cookie`、`api_key`、`password`、`secret`、`token` 等字段。
- 同时脱敏 `thought`、`reasoning`、`chain_of_thought` 等隐藏推理字段。
- 超限时明确失败并回滚，不静默截断成无法恢复的不完整 State。

ToolExecutor 已做结果脱敏；Codec 是持久化入口的额外防线，用于覆盖 Provider 消息和未来扩展字段。

## 7. 安全恢复策略

本阶段不会把数据库中的 running State 直接重新交给 Runtime 执行。

`agent_task.resume_allowed` 当前始终写为 `false`，`load_for_resume()` 会抛出 `UnsafeAgentResumeError`。原因是恢复执行必须同时具备：

- 模型消息协议可恢复。
- 已完成步骤可识别且不会重放。
- 每个工具具备明确幂等语义。
- 非幂等写操作有幂等键或补偿机制。
- 工具副作用和执行结果已可靠持久化。

当前项目还没有保存完整的幂等证明和副作用恢复元数据，因此默认拒绝恢复比盲目重放安全，能避免重复扣款、重复写入或重复触发业务动作。

## 8. Alembic 迁移

迁移文件：`migrations/versions/0006_agent_state_persistence.py`

迁移链已验证：

```text
0005_pgvector_embeddings -> 0006_agent_state (head)
```

本地 Docker PostgreSQL 已实际执行 `alembic upgrade head`，并只读核验：

- `alembic_version = 0006_agent_state`
- `agent_task` 已存在
- `agent_execution_event` 已存在

API Docker 镜像也已重新构建并启动，容器健康检查为 healthy。

## 9. 代码变更清单

新增：

- `app/models/agent_task.py`
- `app/repositories/agent_state_repository.py`
- `app/agent/persistence/__init__.py`
- `app/agent/persistence/codec.py`
- `app/agent/persistence/exceptions.py`
- `app/agent/persistence/service.py`
- `migrations/versions/0006_agent_state_persistence.py`
- `tests/integration/test_agent_persistence.py`
- `docs/phase-10.10-report.md`

修改：

- `app/models/__init__.py`
- `app/agent/__init__.py`
- `app/agent/runtime/controller.py`
- `app/agent/runtime/runtime.py`
- `README.md`

## 10. 验证结果

- Phase 10.10 持久化专项：`7 passed`。
- Agent、Planning、Tool、持久化跨模块回归：`70 passed`。
- 项目全量回归：`219 passed`。
- `python -m compileall -q app scripts tests migrations`：通过。
- Alembic migration head/history：通过，head 为 `0006_agent_state`。
- 本地 PostgreSQL 实际迁移：通过。
- Docker API 容器重新构建：通过，状态 healthy。

## 11. 已知边界

- Runtime 当前保存开始快照和最终终态；执行中每一个中间 State 不会逐条 commit。最终快照仍包含完整事件。实时事件持久化与 SSE 将在 Phase 10.11 统一编排。
- PersistenceService 的 `cancel()` 负责数据库状态转换，不会单独向正在运行的进程发送取消信号；Phase 10.11 的 Agent Service 需要同时调用 `AgentRuntime.cancel()`。
- 当前没有任务查询、事件查询、取消任务 HTTP API。
- 当前不允许从数据库恢复并继续执行任务。
- 用户身份仍沿用项目现有开发测试身份机制，不代表生产级认证。

## 12. 阶段边界

- [x] 完成 Phase 10.10 Agent State 持久化。
- [x] 使用 Alembic 并实际迁移本地 PostgreSQL。
- [x] 默认拒绝不安全任务恢复。
- [x] 未进入 Phase 10.11 Agent Event、SSE 与 API。

下一步需要用户确认后才能进入 **Phase 10.11：Agent Event、SSE 与 FastAPI API**。
