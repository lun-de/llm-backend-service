# Phase 14 安全架构

## 总体链路

```text
签名身份 / 开发身份
        │
        ▼
Security Context ── DB 权威 Membership / RBAC / policy_version
        │
        ├── Agent Runtime ── Tool Guard ── Approval ── Tool ── Output Security
        ├── Workflow ── Tenant Checkpoint Namespace ── HITL Approval
        ├── Multi-Agent ── 父权限 ∩ 子 Agent 所需权限 ── Message Security
        ├── RAG ── Tenant SQL Filter ── Document Security ── Context Isolation
        └── Memory ── Tenant Repository Scope
                    │
                    ▼
          Sensitive Scanner + Security Audit Hash Chain + Metrics
```

## 信任边界

- 可信：服务端 System/Developer 指令、认证层构造的 Security Context、数据库权威
  Tenant/Role/Permission、后端生成的资源过滤条件。
- 不可信：用户输入、RAG 文档、Tool Output、外部文件、Agent Message、LLM 输出。
- LLM 可以提出 Tool Call 或建议操作，但没有权限授予、审批或 Tenant 选择权。

## 授权模型

Policy Engine 采用 Default Deny，判断顺序为跨租户、RBAC Permission、ABAC 部门、
Classification、Resource Scope、Risk/Approval。显式拒绝优先，高风险和 Critical
操作返回 `require_approval`，实际业务入口必须强制执行结果。

正式应用在请求首次解析 Security Context 时由 `AuthorizationService` 从数据库加载
Membership、Role 和 Permission。缓存键包含 `policy_version`，策略
变化后旧缓存自动失效；Token 中的 roles/permissions Claim 不参与最终授权。

## 数据隔离

- PostgreSQL：Agent、Workflow、Multi-Agent、RAG、Memory 和 Audit 查询显式包含
  Tenant 条件；关键唯一键和索引也包含 Tenant。
- pgvector：向量检索 SQL 同时过滤 Chunk Tenant、Document Tenant、KB、Ready 和
  Security Safe 状态。
- LangGraph：Checkpoint Namespace 为 `tenant:{tenant_id}`，恢复前再次验证任务归属。
- 后台任务：从持久化可信快照恢复 Tenant，不从 Payload 或模型输出推断。

当前采用应用层强制过滤与数据库约束的混合方案，未启用 PostgreSQL RLS。若未来
启用 RLS，必须配套独立运行角色、连接池事务级 Tenant 设置和迁移运维方案。

## 内容和敏感数据

Prompt Injection 检测组合多个信号，避免单一关键词误报。文档在 Embedding 前扫描，
检索结果在 Context Builder 前二次扫描；Tool Output 和 Agent Message 同样按不可信
内容处理。

Secret、Token、私钥和数据库连接串默认阻断；手机、邮箱、身份证和通过 Luhn 校验的
银行卡号使用 `[REDACTED:TYPE]` 脱敏。统一 Scanner 用于 LLM 输入、Tool、RAG 和审计。

## Tool 和审批

Tool 调用固定经过 Registry 白名单、Schema、Secret Scan、Policy、Risk/Approval、
Handler、输出扫描、脱敏和大小限制。普通业务函数属于 `in_process_restricted`，没有
被包装成虚假的强 Sandbox。用户代码、Shell 和不可信脚本不得在 API 进程执行。

高风险审批绑定 Tenant、请求人、权限、过期时间和规范化 Payload SHA-256 Digest；
可强制请求人与审批人分离，决策时重新检查 Tenant 与审批权限。

## 审计与可观测性

安全审计与普通日志分表。`event_data` 递归脱敏后写入，每个 Tenant 形成 SHA-256
Hash Chain。Prometheus 只记录低基数 decision/risk/reason，不记录 Tenant、用户、
资源 ID 或内容。Hash Chain 提供篡改检测，不替代生产环境 WORM 外送。
