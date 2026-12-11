# Phase 2 完成报告

## 完成内容

- 基于 Python 3.12 的 FastAPI 应用工厂和异步生命周期。
- `pydantic-settings` 环境配置，`.env` 与 secret 隔离。
- JSON 结构化日志、请求 ID 传播和敏感字段脱敏。
- 统一领域异常、参数校验错误和未知异常响应。
- SQLAlchemy 2 Async、asyncpg、Redis asyncio 客户端及关闭流程。
- Conversation、Message、LLMRequestLog 三个模型及 PostgreSQL 首次迁移。
- 独立 liveness/readiness，readiness 并发探测 PostgreSQL 和 Redis。
- Python 3.12 非 root API 镜像，以及 API/PostgreSQL/Redis Compose 编排。
- 容器 entrypoint 自动执行 Alembic 迁移后再启动 Uvicorn。

## 核心设计

基础设施客户端由进程统一持有和释放，请求级数据库 Session 只管理一次工作单元。Repository 和业务事务会在 Phase 4 建立在此 Session 依赖之上。liveness 不访问外部依赖，避免数据库短暂故障触发容器重启；readiness 用于阻止流量进入未就绪实例。

数据库迁移而不是运行时 `create_all` 是 schema 的唯一发布路径。这样变更可审查、可回滚，并能在 API 启动前失败。消息内容采用 JSONB，为后续工具调用内容块预留结构化空间，但当前没有提前实现 Agent Memory。

## 可选方案

- 日志可改为 structlog；当前标准库实现依赖更少，已满足 JSON、上下文和脱敏需求。
- Redis/PostgreSQL 可使用宿主机服务；Compose 提供版本一致性和更好的从零复现能力。
- 迁移可作为独立一次性 Compose job；当前单实例本地部署使用 entrypoint 更直观，生产多副本时应改为发布流水线中的单独 migration job。
- Docker Desktop 可替代 Colima；本机因 Docker Desktop 下载源重置而使用 Colima，Compose 行为一致。

## 实际验证结果

- Python：3.12.12。
- pytest：11/11 通过，包括领域异常和未知异常不泄露测试。
- 最终测试覆盖率：90%，高于核心模块 80% 目标。
- Docker：API、PostgreSQL、Redis 均通过健康检查。
- Alembic：升级到 `0001_initial`，漂移检查输出 `No new upgrade operations detected.`。
- 数据库：`conversation`、`message`、`llm_request_log` 与 `alembic_version` 已真实创建。
- 恢复验证：API 容器重启后恢复 healthy，liveness 返回 200。

## 当前已知边界

- Phase 2 尚未实现 LLM Provider、聊天、Repository CRUD、工具、结构化输出和业务限流。
- Compose 中数据库密码是本地开发默认值，生产必须通过 secret manager 注入。
- 当前开发栈是单 API 实例；生产扩缩容和独立迁移 job 在部署阶段完善。
- 当前 Docker 栈保持运行，便于下一阶段继续开发；可用 `docker compose down` 停止且保留数据。
