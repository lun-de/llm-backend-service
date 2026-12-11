# Phase 12.6：Workflow 业务持久化实施报告

> 日期：2026-11-27  
> 状态：完成

## 实现内容

- 新增 `workflow_task`：业务状态、可信 owner、Graph 版本、thread ID、创建幂等、乐观锁、调度与 Lease 字段。
- 新增 `workflow_execution`：记录 start/resume/retry/recovery 尝试。
- 新增 `workflow_node_execution`：节点尝试和外部副作用幂等键。
- 新增 `workflow_event`：任务内严格递增 sequence，支持分页和未来 SSE 补偿。
- 新增 Workflow 状态枚举和集中状态机，终态不可逆。
- 新增 `WorkflowRepository` 与事务级 `WorkflowPersistenceService`。
- 创建请求使用 canonical JSON SHA-256；相同用户和 Idempotency-Key 可安全重放，不同 payload 明确冲突。
- 所有 Task/Event 查询使用 authenticated user scope 条件。
- 新增 Alembic `0010_workflow_core`，支持 downgrade。

## 测试与真实数据库验证

```text
定向测试：7 passed
完整回归：341 passed in 3.73s
PostgreSQL revision：0010_workflow_core (head)
```

真实 Docker PostgreSQL 已确认新增：

```text
workflow_event
workflow_execution
workflow_node_execution
workflow_task
```

迁移仅新增表，没有修改 Phase 1—11 现有数据结构。

## 阶段边界

业务 Task/Event 与 LangGraph Checkpoint 仍严格分离。本阶段没有实现 PostgreSQL Saver、Worker Claim/Lease 执行逻辑、Approval 或公开 API。
