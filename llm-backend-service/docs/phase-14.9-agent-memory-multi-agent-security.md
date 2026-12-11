# Phase 14.9：Agent、Multi-Agent 与 Memory 安全

## 阶段目标

本阶段把 Phase 14 的可信 `SecurityContext` 贯穿 Agent Runtime、Multi-Agent
委派和 Memory 数据访问链路，并将租户隔离下沉到 Repository 查询条件。客户端
Payload、LLM 输出和 Agent 消息都不能修改这些可信字段。

## 代码产物

- Agent Runtime：`app/agent/core/context.py`、`app/agent/runtime/`、
  `app/services/agent_service.py`
- Agent 持久化：`app/models/agent_task.py`、
  `app/repositories/agent_state_repository.py`
- Multi-Agent：`app/multi_agent/context.py`、`app/multi_agent/orchestrator.py`、
  `app/multi_agent/execution/adapter.py`、`app/multi_agent/communication/router.py`
- Memory：`app/models/memory.py`、`app/repositories/memory_repository.py`、
  `app/repositories/memory_audit_repository.py`、`app/memory/management/manager.py`
- 数据库迁移：`migrations/versions/0016_agent_memory_multi_tenant.py`

## 强制安全边界

1. Agent API 使用认证层构造的 `SecurityContext`，任务查询条件同时包含
   `tenant_id + user_id + task_id`。
2. 后台 Agent 执行明确携带 Security Context；持久化时写入可信 tenant，不能从
   Agent State 或模型输出恢复租户。
3. Multi-Agent 创建时保存最小安全快照。Worker 重建后台上下文后，子 Agent
   权限取 `父权限 ∩ Agent Definition.required_permissions`。
4. Agent Definition 的权限检查采用 fail closed：缺少所需权限时不可选择该 Agent。
5. Agent Message 在入库前按不可信内容执行 Prompt Injection 检测。
6. Memory、Memory Audit、Memory User Setting 均以 Tenant 隔离；用户设置主键升级为
   `(tenant_id, user_id)`。
7. 历史数据在迁移中明确归入 `dev-tenant`，随后字段收紧为非空。

## 数据库变化

- `agent_task.tenant_id`
- `multi_agent_collaboration.tenant_id`
- `multi_agent_collaboration.security_snapshot`
- `memory_record.tenant_id`
- `memory_audit_event.tenant_id`
- `memory_user_setting.tenant_id`
- 幂等键、查询索引、Memory 活跃内容唯一索引均纳入 Tenant。

## 测试产物

- `tests/unit/test_multi_agent_permission_security.py`
- `tests/integration/test_agent_memory_multi_tenant_security.py`
- 原有 Agent、Memory、Multi-Agent API 与编排回归测试

重点验证同一 `user_id` 在不同 Tenant 下仍不能读取 Agent Task、Multi-Agent
Collaboration 或 Memory Setting，以及子 Agent 无法通过委派获得父上下文没有的权限。

## 明确边界

本阶段采用应用层强制 Tenant 查询和数据库约束的混合方案；尚未启用 PostgreSQL
RLS。RLS 需要独立数据库角色、连接池 `SET LOCAL` 与运维策略，不能在没有完整连接
身份设计时虚构为已实现能力。
