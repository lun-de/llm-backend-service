# Phase 14.8：Workflow、Checkpoint 与安全审批

## 交付内容

- Workflow Task 增加可信 Tenant，幂等键和查询索引纳入 Tenant 范围。
- LangGraph Checkpoint 使用 `checkpoint_ns=tenant:{tenant_id}`，避免相同 thread_id 跨租户碰撞。
- Worker 从持久化任务恢复 tenant，不从 Graph State 或模型输出读取租户。
- 现有 Workflow Approval 增加 requester、风险、审批权限、过期时间和操作参数摘要。
- 高风险审批默认支持请求人/审批人职责分离。
- 审批操作绑定规范化请求参数的 SHA-256；恢复执行前可据此校验参数未被修改。
