# Phase 14.11：综合安全攻击与回归验证

## 攻击矩阵

| 攻击场景 | 强制控制点 | 验证用例 |
|---|---|---|
| 未授权 Tool | Tool Executor 前置 Permission Guard | `test_tool_security_guard.py` |
| 高风险 Tool 绕过审批 | Risk/Approval Guard | `test_high_risk_tool_cannot_bypass_approval` |
| Tool 参数 Secret | 执行前 Sensitive Scanner | `test_tool_arguments_secrets_and_malicious_output_are_blocked` |
| 恶意 Tool Output | 输出 Prompt Injection 检测 | 同上 |
| 跨租户 KB / Vector 检索 | Repository 与 pgvector SQL Tenant 条件 | `test_rag_security.py` |
| RAG 文档投毒 | Ingestion 和检索后二次扫描 | `test_security_content.py`、RAG Security 集成测试 |
| Agent Task IDOR | tenant + user + id 查询 | `test_agent_memory_multi_tenant_security.py` |
| Memory 跨租户 | Repository 固定 Tenant Scope | 同上 |
| Multi-Agent 跨租户 | Collaboration 根对象 Tenant Scope | 同上 |
| 子 Agent 提权 | 父权限与 Definition 权限取交集 | `test_multi_agent_permission_security.py` |
| Checkpoint 越权恢复 | Tenant Namespace + Workflow Tenant 查询 | `test_phase14_attack_scenarios.py` |
| 审批跨租户/自我批准 | Tenant、职责分离、审批权限、Payload Digest | `test_workflow_security.py`、攻击测试 |
| 审计敏感信息泄漏 | 递归脱敏后写入 | `test_security_audit.py` |
| 审计内容篡改 | Tenant 级 SHA-256 Hash Chain | `test_security_audit.py` |

## 验证命令

```bash
.venv/bin/python -m compileall -q app migrations tests
.venv/bin/pytest -q
.venv/bin/alembic heads
docker compose config --quiet
```

## 安全结论

- 授权和 Tenant 判断发生在后端与数据访问层，LLM 不是最终决策者。
- 越权资源统一返回不存在或拒绝，不向攻击者暴露目标资源归属。
- 外部文档、Tool Output 和 Agent Message 始终是不可信内容。
- Secret 不进入 LLM、Tool 执行结果或安全审计；PII 按类型占位符脱敏。
- 高风险操作返回审批要求，审批人与请求人可强制分离，审批绑定规范化 Payload
  Digest，并在 API 决策时验证 Tenant 和审批权限。

## 未虚构的边界

- 普通 Python Tool 当前是受限进程内执行，不是强 Sandbox；不允许执行用户代码、
  Shell 或不可信脚本。此类 Tool 必须在独立容器或受控执行服务中实现后才能注册。
- 当前 Tenant 隔离是应用查询条件、数据库约束和 Checkpoint Namespace 的混合方案，
  未声称已经启用 PostgreSQL RLS。
- Hash Chain 能检测篡改，但数据库超级用户仍可删除整条链；高合规部署应外送 WORM。
