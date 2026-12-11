# Phase 8 完成报告：最终验收

## 1. 最终结论

Phase 8 已于 2026-11-16 完成，Phase 1—8 至此全部结束。项目通过自动化测试、依赖检查、代码编译、API 集成测试、独立 Docker 从零启动、数据库迁移可逆性测试、真实 Ollama Qwen 调用和 README 启动流程核验。

最终判定：项目能够在本机通过 Docker Compose 从零构建并启动，可以直接调用本机 Ollama `qwen3:8b` 完成普通对话、SSE、工具调用和结构化输出。

## 2. 验收环境

| 项目 | 实际环境 |
|---|---|
| 操作系统 | macOS |
| 项目 Python | 3.12.12 |
| Docker | 29.9.3 |
| Docker Compose | 5.7.0 |
| Ollama Client/Server | 0.40.14 |
| 本地模型 | `qwen3:8b`，5.2 GB |
| PostgreSQL | `postgres:17-alpine` |
| Redis | `redis:7.4-alpine` |

本机系统自带 `python3` 是 3.9.6，但项目虚拟环境、Dockerfile 和验收运行时均为 Python 3.12.12，因此没有使用系统 Python 运行项目。

## 3. 自动化测试

执行：

```bash
.venv/bin/python -m pip check
.venv/bin/python -m compileall -q app tests migrations
.venv/bin/pytest --cov=app --cov-report=term-missing
docker compose config --quiet
```

结果：

```text
No broken requirements found.
66 passed
应用总体覆盖率：92%
compileall：通过
Docker Compose 配置解析：通过
```

测试包含 Unit Test 和基于 ASGI 的 API Integration Test；模型调用均有 Stub 隔离，测试套件不依赖外网或真实模型。

## 4. Docker 从零启动

为了不影响已运行在 8000 端口的日常服务，最终验收创建了独立 Compose 项目 `llm-backend-phase8`，使用全新网络、PostgreSQL 数据卷、Redis 数据卷和 API 镜像，并将 API 临时映射到 18080。

从零启动结果：

```text
llm-backend-phase8-postgres-1  healthy
llm-backend-phase8-redis-1     healthy
llm-backend-phase8-api-1       healthy
```

镜像从 `python:3.12.12-slim` 成功构建，使用非 root `app` 用户运行。API 容器按以下顺序启动：

```text
PostgreSQL/Redis healthcheck
→ API entrypoint
→ alembic upgrade head
→ Uvicorn
→ API readiness healthcheck
```

容器能通过 `host.docker.internal:11434/v1` 访问宿主机 Ollama。

## 5. 健康检查与基础设施

实际响应：

- `GET /api/v1/health/live`：200。
- `GET /api/v1/health/ready`：200。
- PostgreSQL：`status=ok`。
- Redis：`status=ok`，`redis-cli ping` 返回 `PONG`。
- `GET /openapi.json`：包含全部 10 个业务路径。
- `GET /metrics`：返回 Prometheus Counter、Histogram、Gauge 和 rejection Counter。
- 每个 HTTP 响应包含 `X-Request-ID`。

## 6. 数据库迁移测试

首次空库启动自动执行：

```text
upgrade -> 0001_initial
```

生成表：

- `alembic_version`
- `conversation`
- `message`
- `llm_request_log`

`alembic check` 返回 `No new upgrade operations detected`，说明 ORM Metadata 与迁移脚本一致。

随后在独立验收数据库执行完整可逆性测试：

```text
0001_initial → downgrade base
业务表全部删除，只保留 alembic_version
base → upgrade head
三张业务表全部恢复
alembic current = 0001_initial (head)
API 重启并恢复 healthy
```

## 7. 真实 Ollama Qwen API 验收

所有请求通过 Docker API 容器访问宿主机 `qwen3:8b`，没有使用 Stub。

### 普通聊天

输入要求一句话解释 Python 异步价值，实际返回：

```text
提高程序的并发性能和资源利用率。
```

Usage：input 43、output 10、total 53。

### Structured Outputs

输入 80 笔订单、总金额 12000.5 元、15 笔重复支付重试，输出成功通过 JSON Schema 和 Pydantic strict 校验：

```json
{
  "order_count": 80,
  "total_amount": 12000.5,
  "risk_level": "high",
  "analysis": "订单中存在15笔重复支付重试，需重点核查支付记录以避免资金损失。"
}
```

### Function Calling

模型成功调用：

- `query_order_count`
- `query_order_amount`
- `query_reconciliation_status`

模型读取三个工具结果并生成最终中文总结。工具聊天累计 Usage：input 839、output 142、total 981。

### SSE

实际收到：

```text
message_start × 1
content_delta × 5
message_end × 1
error × 0
```

### 持久化与权限

- 同一会话保存了普通、结构化、工具和流式消息。
- 消息类型包含 `text`、`structured_input`、`structured`、`tool_call` 和 `tool_result`。
- 另一个 `X-User-ID` 读取该会话返回 `404 CONVERSATION_NOT_FOUND`。
- `llm_request_log` 成功记录 4 次模型业务调用，总 Token 1376。

## 8. 限流与监控验收

使用独立用户在 60 秒窗口内连续调用：

```text
前 60 次：HTTP 200
第 61 次：HTTP 429 RATE_LIMIT_EXCEEDED
Retry-After：60
```

Prometheus 同时产生：

```text
llm_backend_request_rejections_total{reason="rate_limit"} 1
```

聊天、SSE、工具和结构化接口均产生基于路由模板的请求量及延迟 Histogram。

## 9. 验收中发现并修复的问题

容器使用 `--no-access-log`，但应用日志初始化曾让 `uvicorn.access` 继续向根日志器传播，导致每个请求同时输出 Uvicorn 日志和统一中间件日志。

最终修复：

- 清空并禁用 `uvicorn.access`。
- 保留 `RequestContextMiddleware` 的统一结构化访问日志。
- 增加自动化测试防止回归。
- 重建容器后使用固定 `request_id` 验证只产生一条访问日志。

修复后测试由 65 个增加到 66 个，全部通过。

## 10. README 验证

README 的关键步骤均与实机结果一致：

```bash
cp .env.example .env
ollama pull qwen3:8b
docker compose up --build -d
curl http://localhost:8000/api/v1/health/ready
docker compose logs -f api
```

需要注意：启动 Docker API 前，宿主机 Ollama 服务必须处于运行状态。macOS Ollama App 通常会自动启动服务，也可以手动运行 `ollama serve`。

## 11. 最终已知边界

- 当前生产环境没有正式 JWT/OAuth 身份提供者；开发环境使用 `X-User-ID`，生产模式会主动拒绝该方案。
- 工具是演示用确定性业务工具，不连接真实订单数据库。
- Python 依赖使用版本范围而不是 lock file；构建已验证可用，但严格可复现发布可后续增加 lock/constraints 文件和镜像 digest。
- Prometheus 指标是单进程内存状态；多 Worker 模式需要 multiprocess 指标方案。
- 尚未提供 Grafana Dashboard、告警规则、OpenTelemetry Trace 和正式 CI/CD。
- Local Qwen 的吞吐和延迟取决于宿主机硬件，默认并发限制为 2。
