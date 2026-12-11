# Phase P1：组织架构与权限组基础模型

## 目标

Phase P1 建立企业权限模型的数据库基础，为后续知识库 ACL、检索过滤和前端权限组控制台提供稳定的数据边界。本阶段只负责模型、约束、索引和本地开发种子数据，不改变现有授权判定逻辑。

## 数据模型

| 表 | 作用 | 关键关系 |
| --- | --- | --- |
| `security_organization_unit` | 租户内的组织树节点 | `parent_id` 自关联；`company/division/department/team` 四级类型 |
| `security_user_organization` | 用户与组织节点的归属 | `(tenant_id, user_id, organization_unit_id)` 复合主键；支持主组织标记 |
| `security_permission_group` | 权限组定义 | 可绑定组织节点，也可通过 `parent_group_id` 形成组层级 |
| `security_group_member` | 用户加入权限组 | `(tenant_id, group_id, user_id)` 复合主键；支持暂停和到期 |
| `security_group_role` | 权限组绑定角色和作用域 | 作用域支持 `tenant`、`organization_unit`、`group`、`resource` |

现有 `security_role`、`security_permission`、`security_role_permission` 和
`security_resource_grant` 保持不变。P1 的组角色通过 `role_id` 复用既有角色权限，不复制权限定义。

## 约束与索引

- 组织编码和权限组编码在租户内唯一。
- 组织节点、权限组成员、权限组角色均有状态约束，当前只允许 `active` 或 `suspended`。
- 组织层级不能为负数；组织类型和组类型使用数据库 `CHECK` 约束。
- 组角色的同一租户、组、角色、作用域组合唯一，避免重复授权。
- 用户、组织、权限组和角色查询均按租户建立复合索引，后续授权查询可直接使用租户边界。

## 本地种子数据

迁移 `0017_security_org_groups` 会创建以下开发数据：

- 全局角色：`platform_admin`、`tenant_admin`、`knowledge_base_admin`、`knowledge_base_editor`、`knowledge_base_reader`、`knowledge_base_query_only`、`security_auditor`、`oncall_operator`。
- 组织：租户 `dev-tenant` 下的 `dev`（`company`）。
- 权限组：`local-developer`（本地开发组）。
- 成员：`dev-user` 加入 `local-developer`（P2 迁移会进一步绑定 `tenant_admin` 角色）。

这些是本地开发默认数据，生产环境应由租户初始化流程创建真实组织、成员和权限组。

## 执行与验证

在项目目录执行：

```bash
docker compose build api worker
docker compose up -d api worker
docker compose exec api alembic current
```

期望版本为：

```text
0017_security_org_groups (head)
```

检查表和种子数据：

```bash
docker compose exec postgres psql -U llm -d llm_backend \
  -c "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename LIKE 'security_%' ORDER BY tablename;"

docker compose exec postgres psql -U llm -d llm_backend \
  -c "SELECT code,name FROM security_role ORDER BY code; SELECT code,name FROM security_permission_group;"
```

模型单测位于 `tests/unit/test_models.py`，覆盖 PostgreSQL DDL 编译、P1 关键约束和 JSONB 字段声明。

## 与后续阶段的边界

P1 尚未做以下事情：

1. `AuthorizationService` 不会自动从权限组展开角色。
2. 尚未提供组织、权限组、成员和组角色 API。
3. 知识库 ACL 和 RAG 检索尚未读取权限组作用域。
4. 前端尚未提供组织架构或权限组管理页面。

上述能力分别在 P2（授权上下文和管理 API）、P3（知识库 ACL 与检索过滤）、P4（前端控制台）和 P5（越权测试、审计与缓存失效）实施。
