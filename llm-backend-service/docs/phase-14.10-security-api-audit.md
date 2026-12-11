# Phase 14.10：Security API、审计与可观测性

## 阶段产物

- `app/security/audit/service.py`：安全审计唯一追加入口
- `app/api/v1/security.py`：Security Context、授权、策略、审批、审计、事件和扫描 API
- `app/core/monitoring.py`：安全决策 Prometheus 指标
- `tests/integration/test_security_audit.py`
- `tests/integration/test_security_api.py`
- `tests/unit/test_security_observability.py`

## Security API

- `GET /api/v1/security/me`
- `GET /api/v1/security/permissions`
- `POST /api/v1/security/authorize`
- `GET|POST /api/v1/security/policies`
- `PUT /api/v1/security/policies/{policy_id}`
- `GET /api/v1/security/approvals`
- `GET /api/v1/security/audits`
- `GET /api/v1/security/events`
- `POST /api/v1/security/scan`

`/authorize` 只检查当前已认证主体，资源 Tenant 始终取可信 Security Context，客户端
不能指定其他 Tenant。策略、审批、审计和事件查询需要明确的管理权限，并在 SQL 中
强制 Tenant 条件。

## 防篡改审计

每条审计记录写入前递归扫描 `event_data`：Secret 和 PII 均替换为类型占位符，不保存
命中原文。审计哈希使用规范化 JSON 和 SHA-256：

```text
event_hash = SHA256(previous_hash + 当前审计事实)
```

同一 Tenant 写入前锁定 Tenant 行，避免并发写入产生两个链头。`verify_chain()` 会重新
计算完整链并发现数据库内容篡改。该设计提供篡改可检测性；它不等同于外部 WORM
存储。生产高合规场景仍应把审计流复制到独立、限制删除权限的日志存储。

## 权限缓存

`AuthorizationService` 只缓存角色和权限代码，缓存键为
`(tenant_id, user_id, policy_version)`。策略变更会原子递增 Tenant 的
`policy_version`，新请求不会命中旧版本缓存。缓存有 2048 条硬上限。

## 可观测性

新增 `llm_backend_security_decisions_total`，只包含 decision、risk_level、reason
三类稳定标签。Tenant、用户、资源 ID、Prompt 和敏感内容都不会进入指标标签。

## 明确边界

- 管理 API 不会从 JWT 的 roles/permissions Claim 直接授权，生产部署必须在数据库中
  配置 Membership、Role 和 Permission。
- 审计表不提供更新或删除 API。
- 扫描接口返回脱敏文本和 Finding 类型，不返回命中的 Secret 值。
