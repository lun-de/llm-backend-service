# Phase 12.9：Human-in-the-Loop

## 实现

- 新增 `workflow_approval` 与迁移 `0011_workflow_approval`。
- 使用 LangGraph `interrupt()` 暂停、`Command(resume=...)` 恢复。
- 审批严格按任务 `user_id` 隔离；当前项目没有可信 tenant/RBAC，因此不虚构租户权限。
- 审批参数采用白名单，决策使用 `row_version` 乐观锁，已决审批不能再次提交。
- Worker 遇到 interrupt 时写入 Approval 和公开事件，释放 Lease；决策后进入 resuming。

## 幂等边界

interrupt 所在 Node 恢复时可能从头执行。该 Node 只能做纯计算；任何外部写必须使用 `workflow_node_execution.idempotency_key` 防重。

