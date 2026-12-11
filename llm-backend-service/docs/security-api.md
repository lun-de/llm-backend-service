# Phase 14 Security API

所有接口前缀为 `/api/v1/security`。开发环境使用 `X-User-ID` 和固定开发 Tenant；生产
环境忽略身份 Header，只接受配置 Issuer/Audience 的 HS256 Bearer JWT。Token 必须包含
`sub`、`tid`、`exp`，但 Token 内的 roles/permissions 不直接授权。

| 方法与路径 | 作用 | 权限 |
|---|---|---|
| `GET /me` | 返回可信 Security Context，不返回 Token | 已认证 |
| `GET /permissions` | 返回当前角色、权限和策略版本 | 已认证 |
| `POST /authorize` | 检查当前主体对资源的操作 | 已认证 |
| `GET /policies` | 查询当前 Tenant 策略 | `security.policy.read` |
| `POST /policies` | 创建版本化策略 | `security.policy.write` |
| `PUT /policies/{id}` | 更新策略并递增版本 | `security.policy.write` |
| `GET /approvals` | 查询当前 Tenant 审批 | `security.approval.read` |
| `GET /audits` | 查询审计并返回链校验状态 | `security.audit.read` |
| `GET /events` | 查询安全事件 | `security.event.read` |
| `POST /scan` | 扫描并返回脱敏文本 | 已认证 |

授权请求示例：

```json
{
  "action": "read",
  "resource_type": "knowledge_base",
  "resource_id": "资源 UUID",
  "required_permission": "knowledge_base.read",
  "classification": "internal",
  "risk_level": "low",
  "requires_approval": false
}
```

响应的 `effect` 为 `allow`、`deny` 或 `require_approval`。`/authorize` 不接受 user_id
或 tenant_id，因此不能代替其他主体检查或伪造资源 Tenant。它是决策接口，实际资源
Repository、Tool Executor 和 Workflow 仍会独立强制执行安全边界。

敏感扫描示例：

```bash
curl -X POST http://localhost:8000/api/v1/security/scan \
  -H 'X-User-ID: dev-user' -H 'Content-Type: application/json' \
  -d '{"text":"邮箱 test@example.com，api_key=不要放真实密钥"}'
```

Finding 仅包含类型、位置和动作，不返回命中的原始值。
