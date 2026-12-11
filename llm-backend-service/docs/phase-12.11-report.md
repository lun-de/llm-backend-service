# Phase 12.11：Workflow API 与 SSE

## API

已实现创建、状态、结果、执行历史、事件分页、SSE、暂停、恢复、取消、审批列表、审批详情和审批决策接口，详见 `docs/workflow-api.md`。

所有查询和操作都带 `user_id` 条件。创建支持 `(user_id, idempotency_key)` 幂等；相同 key 不同请求冲突。

## SSE

- 数据库事件是事实来源，连接不是任务生命周期载体。
- `id` 使用任务内单调递增 sequence。
- 支持 `Last-Event-ID` 回放、心跳和多个订阅者独立 cursor。
- 客户端断开不会取消 Worker 任务。

