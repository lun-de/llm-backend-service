# P2-P5：组织权限组、知识库 ACL 与登录控制台

## P2：权限组接入授权上下文

`AuthorizationService.hydrate()` 现在同时加载：

- 用户直接绑定的角色；
- `security_group_member` 中有效的权限组成员关系；
- `security_group_role` 绑定的角色、作用域和过期时间；
- 用户组织节点和组角色资源范围。

最终权限统一写入不可变 `SecurityContext`，新增 `permission_group_ids`。权限组、成员、组角色或组织变更时递增 `security_tenant.policy_version`，使授权缓存自动失效。

管理 API：

```text
GET  /api/v1/security/organization-units
POST /api/v1/security/organization-units
GET  /api/v1/security/groups
POST /api/v1/security/groups
POST /api/v1/security/groups/{group_id}/members
POST /api/v1/security/groups/{group_id}/roles
```

## P3：知识库 ACL 与 RAG 过滤

新增 `knowledge_base_acl`，按权限组授予 `read`、`write`、`manage` 三种操作权限，并支持 `allow/deny`。访问规则如下：

1. 知识库 Owner 默认可以访问自己的知识库。
2. 非 Owner 必须同时满足：属于 ACL 指定的有效权限组，且存在有效 `allow` 规则。
3. 同一动作命中 `deny` 时优先拒绝。
4. Tenant 永远由可信 `SecurityContext` 注入，客户端不能提交替代租户。

已接入过滤的功能：

- 知识库列表、详情和删除；
- 文档上传、列表、读取、重处理、删除和 Chunk 查看；
- `/api/v1/retrieval/search` 向量检索；
- `/api/v1/rag/chat`、`/api/v1/rag/chat/stream`；
- `/api/v1/rag/auto-chat` 自动跨可见知识库问答。

ACL 管理 API：

```text
GET    /api/v1/knowledge-bases/{knowledge_base_id}/acl
POST   /api/v1/knowledge-bases/{knowledge_base_id}/acl
DELETE /api/v1/knowledge-bases/{knowledge_base_id}/acl/{acl_id}
```

## P4：前端登录与权限组控制台

前端 `web-console` 新增登录页：

```text
用户：dev-user
密码：dev-password
```

登录成功后保存访问 Token 和用户 ID；所有 API 请求自动携带 `Authorization` 与 `X-User-ID`。系统与权限页面新增“组织与权限组”面板，可以查看组织树、创建权限组并添加初始成员。

生产环境不会使用本地密码登录，`POST /api/v1/auth/login` 会明确返回 `AUTH_EXTERNAL_IDP_REQUIRED`，应接入企业 OIDC/SSO。

## P5：审计、越权与缓存失效

- 组织、权限组、成员、组角色和知识库 ACL 写操作追加 `SecurityAuditService` 审计记录。
- 所有授权缓存键包含 Tenant `policy_version`。
- 权限变更自动递增版本，下一次请求重新从数据库加载权限。
- ACL 查询不返回其他租户数据；无权知识库统一返回 404，避免资源存在性泄露。
- 本地已验证：`alice` 通过权限组 ACL 可以看到授权知识库，未授权用户看不到；API、PostgreSQL、Redis、Worker 和前端容器均健康。

## 部署

```bash
cd "/Users/delun.cai/Documents/New project/llm-backend-service"
docker compose build api worker web-console
docker compose up -d api worker web-console
docker compose exec api alembic current
```

当前数据库版本：`0020_security_console_perms (head)`。

本地开发环境的 `dev-user` 属于 `local-developer` 权限组。该组默认绑定
`tenant_admin`、`oncall_operator` 和 `security_auditor` 三个角色，并补齐
安全策略/审批权限，因此可以访问系统与权限页的组织、权限组、策略、审批、
审计和安全事件 Tab，同时可以查询、更新和关闭错误收集业务事件。生产租户
不会因为这些本地迁移自动获得上述权限。
