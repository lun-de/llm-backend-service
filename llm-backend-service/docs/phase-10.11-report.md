# Phase 10.11：Agent API 与 SSE 实施报告

## 1. 阶段目标与边界

本阶段在 Phase 10.2—10.10 的 Core、Runtime、工具、Planning 和持久化能力之上，提供可调用的 FastAPI API 与实时 SSE。只实施 Phase 10.11，不进入 Phase 10.12 综合验收。

公开接口：

```text
POST /api/v1/agents/run
POST /api/v1/agents/run/stream
GET  /api/v1/agents/tasks/{task_id}
GET  /api/v1/agents/tasks/{task_id}/events?after_sequence=0&limit=100
POST /api/v1/agents/tasks/{task_id}/cancel
```

## 2. 模块职责

- `app/api/v1/agents.py`：解析 HTTP 参数、编码 SSE、返回统一响应信封，不承载 Agent 业务逻辑。
- `app/schemas/agent.py`：请求、终态、任务、事件分页与取消响应的 Pydantic 契约。
- `AgentService`：用户归属校验、工具白名单、服务端配额收敛、查询、分页与取消编排。
- `AgentTaskManager`：当前进程后台任务、SSE 订阅和进程内取消通知。
- `ExecutionController`：通过单消费者队列按序提交每个中间 State，使 SSE 能看到真实执行进度。
- PostgreSQL：保存任务、完整安全 State 和顺序事件，是查询与审计的事实来源。

## 3. 执行与 SSE 语义

普通 Run 在 HTTP 请求内等待 Agent 终态并返回 `AgentRunResult`。Agent 自身 timeout 由 `ExecutionController` 控制，HTTP 中间件不会提前打断其终态清理。

Stream Run 创建独立 `asyncio.Task`，等待初始 running 快照成功落库后建立 SSE：

```text
Runtime State -> 串行 PersistenceService -> PostgreSQL
              -> AgentTaskManager       -> SSE subscriber queue
```

每帧携带 `task_id`、`request_id`、`type`、`sequence`、`step_number` 和时间。事件只包含公开摘要；领域模型和持久化 Codec 会共同拒绝或脱敏 hidden reasoning、Token、Cookie、密码等字段。

客户端断开只执行 unsubscribe，不取消后台任务，也不写入虚假成功、失败或取消状态。慢订阅者队列满时不会阻塞 Agent；客户端可以用事件分页接口按 sequence 补齐。

## 4. 权限、配额与取消

- 身份继续沿用项目现有开发测试 `X-User-ID`；生产环境仍明确返回 `AUTH_NOT_CONFIGURED`，没有声称具备生产认证。
- Task 和 Event 查询都通过 `(task_id, user_id)` 隔离；不存在和越权统一返回 404。
- `conversation_id` 在启动前校验 owner。
- `allowed_tools` 必须是服务端 `TOOL_ALLOWED_NAMES` 的子集。
- max steps、tool calls、timeout 等客户端值只能小于等于服务端硬上限。
- Cancel 先幂等写入 `cancel_requested_at`，再通知当前进程 Runtime；执行器完成资源清理后才写入不可逆的 `cancelled` 终态。
- 对终态重复取消是幂等操作，不改变终态。

## 5. 数据库迁移

新增迁移 `0007_agent_api`：

```text
agent_task.cancel_requested_at timestamptz NULL
```

该字段区分“已经请求取消”和“执行器已经清理完成并进入 cancelled”。

## 6. 可观测性与资源清理

- HTTP 路由继续使用统一 request ID、结构化日志、限流和并发保护。
- 新增 `llm_backend_agent_runs_total{status}`。
- 新增 `llm_backend_agent_run_duration_seconds{status}`。
- 应用关闭时通知活动 Agent 取消并等待后台任务回收，然后关闭 Redis 与数据库连接池。

## 7. 测试与验收

新增 `tests/integration/test_agent_api.py`，覆盖：

- 普通 Agent Run。
- Task 查询与用户隔离。
- Event 有界分页。
- SSE 事件顺序、task/request ID 和终态。
- 取消请求持久化、进程内通知和幂等重复取消。
- 中间 State 逐步落库。

验证结果：

- Python `compileall` 通过。
- 全量自动化测试：`222 passed`。
- 本地 PostgreSQL Alembic 版本：`0007_agent_api`。
- Docker API、PostgreSQL、Redis：全部 `healthy`。
- 真实本地 Ollama Qwen 普通 Run：完成，返回 `Phase 10.11 Agent API 正常`。
- 真实本地 Ollama Qwen SSE：依次收到 `agent_started`、`agent_thinking`、`agent_step_completed`、`agent_completed`，task/request ID 与 sequence 完整。

## 8. 技术取舍与已知边界

- 采用 PostgreSQL 作为事实来源、内存队列做单进程实时广播，未引入新的消息中间件。
- 当前 Docker 默认单 API 进程，进程内实时取消和广播有效。
- 多 Worker/多副本下，任务查询和取消请求时间仍可通过数据库看到，但实时跨进程广播和取消通知并不可靠；不能将其描述为分布式调度能力。后续需要 Redis Stream/PubSub 或可靠任务队列。
- V1 仍不自动恢复崩溃前任务，`resume_allowed=False`。
- 当前订单工具的数据源仍明确是确定性 Mock；知识库检索走真实 RAG 服务。
- 生产身份提供方尚未接入。

## 9. 验收结论

- [x] 五个 Agent API 已实现。
- [x] Controller 与 Service 职责分离。
- [x] Pydantic 请求和响应契约已实现。
- [x] 用户隔离、工具白名单与服务端配额已实现。
- [x] 中间事件持久化和 SSE 实时推送已实现。
- [x] SSE 断开不改变任务终态。
- [x] 幂等取消与异步资源清理已实现。
- [x] request ID、日志、HTTP 指标和 Agent 指标已接入。
- [x] 未暴露隐藏推理和敏感字段。
- [x] 未进入 Phase 10.12。
