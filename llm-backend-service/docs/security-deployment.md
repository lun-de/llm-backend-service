# Phase 14 安全部署说明

## 本地 Docker

```bash
cp .env.example .env
ollama pull qwen3:8b
ollama pull qwen3-embedding:0.6b
docker compose up --build -d
docker compose exec api alembic upgrade head
docker compose ps
curl -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/security/me
```

PostgreSQL 在容器中运行，宿主机连接地址为 `localhost:5433`，数据库、用户和本地默认
密码分别为 `llm_backend`、`llm`、`llm`。该密码只适合本地开发。

## 生产必须配置

```dotenv
APP_ENV=production
SECURITY_JWT_HS256_SECRET=由SecretManager注入的高强度随机值
SECURITY_JWT_ISSUER=https://identity.example.com
SECURITY_JWT_AUDIENCE=llm-backend-service
```

生产环境还必须：

1. 在 `security_tenant`、Membership、Role、Permission、User Role 中配置权威授权数据。
2. 使用 Secret Manager 注入数据库、JWT 和外部 Provider 凭证，不写入镜像或 Git。
3. 使用 TLS、私有网络和最小权限数据库账号；禁止公开 PostgreSQL、Redis。
4. 将安全审计复制到独立受限或 WORM 存储，并设置保留和告警规则。
5. 对 Policy、Role 或 Permission 变更递增 Tenant `policy_version`，使缓存失效。
6. 用户代码、Shell、不可信脚本必须部署到独立强隔离执行服务，不能注册为进程内 Tool。
7. 备份加密并定期演练恢复；审计备份与业务数据使用独立访问权限。

## 升级与回滚检查

```bash
docker compose exec api alembic heads
docker compose exec api alembic upgrade head
docker compose exec api python -m compileall -q app migrations
docker compose logs --tail=200 api worker
```

0013—0016 会为既有数据回填 `dev-tenant` 后收紧非空约束。生产迁移前应先确认历史数据
真实 Tenant 归属；若不是单租户历史库，需要先执行专门的数据归属修复，不能直接把
所有历史数据长期保留在 `dev-tenant`。
