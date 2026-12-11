# Phase 12.7：PostgreSQL Checkpoint 与独立 Worker

## 设计结论

- 业务状态继续保存于 `workflow_task/workflow_execution/workflow_event`。
- Graph State 使用官方 `AsyncPostgresSaver`，独立 psycopg 连接池，不复用 SQLAlchemy Session。
- Worker 以 PostgreSQL 为事实队列，使用 `FOR UPDATE SKIP LOCKED`、Lease 和心跳认领任务。
- Saver 与 Graph 编译在异步进程启动阶段完成，避免请求期重复初始化。

## 实现

- `app/workflow/checkpoint/postgres.py`：官方 Checkpointer 生命周期。
- `app/workflow/worker/`：Dispatcher、Claim/Lease Worker 与 Docker runner。
- `WorkflowRepository`：claim、renew、release、过期任务查询、Execution 更新。
- Docker Compose 新增独立 `worker` 服务。

## 验证

- SQLite 定向测试验证认领、续租、错误 owner 保护和释放。
- Docker PostgreSQL 已生成 `checkpoints/checkpoint_blobs/checkpoint_writes/checkpoint_migrations`。
- 真实容器任务产生 9 条 Checkpoint，业务 Execution 为 completed。

