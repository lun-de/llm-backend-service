# Phase 14.4：Tenant、RBAC/ABAC 与 Policy Engine

## 交付内容

- 新增 Tenant、Membership、Role、Permission、User Role、Resource Grant 和版本化 Policy 模型。
- 新增统一 `SecurityPolicyEngine`，实现 Tenant Boundary、RBAC、Department/Classification/Resource Scope ABAC。
- 决策采用显式拒绝优先和 Default Deny，高风险操作返回 `require_approval`。
- 新增 `AuthorizationService`，角色和权限只从数据库权威记录加载，不直接信任 Token Claim。
- 新增追加式安全审计和安全事件数据模型，为后续执行链审计提供统一承载。
