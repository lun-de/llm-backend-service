# Phase 7 完成报告：工程化保护与可观测性

## 1. 阶段结论

Phase 7 已完成。本阶段在原有业务接口外增加统一 HTTP 保护层，并强化已经存在的 LLM Provider 保护层：

- 请求级超时与稳定 `504` 错误。
- Redis 跨进程固定窗口限流。
- 单进程 ASGI 全生命周期并发控制。
- Provider 可恢复错误的指数退避、抖动重试和重试日志。
- `X-Request-ID` 请求链路追踪。
- JSON 结构化访问日志及敏感字段脱敏。
- Prometheus HTTP Counter、Histogram、Gauge 和拒绝原因指标。

## 2. 两层保护模型

```text
HTTP 请求
  → Request ID
  → Redis 限流
  → 并发信号量
  → 请求总超时
  → FastAPI / Service
  → Provider 并发信号量
  → Provider 单次超时
  → 可恢复错误有限重试
  → Ollama / OpenAI
```

HTTP 层保护整个服务，避免请求堆积拖垮数据库和事件循环；Provider 层只保护模型上游，避免 Ollama 或 OpenAI 的连接和配额被瞬时并发压垮。两层职责不同，不能只保留其中一层。

## 3. 请求超时

普通接口使用 `asyncio.timeout()` 包住完整 ASGI 调用。超时后取消下游协程并返回：

```json
{
  "request_id": "...",
  "error": {
    "code": "REQUEST_TIMEOUT",
    "message": "Request processing timed out",
    "details": {}
  }
}
```

SSE `/api/v1/chat/stream` 不使用普通请求总超时，因为流可能合法地持续较长时间；它继续受 Local Qwen/OpenAI Provider 超时、客户端取消和流资源关闭逻辑保护。

## 4. 重试策略

重试只发生在 Provider 层，且仅针对 `retryable=True` 的错误：超时、连接失败、429、408/409 和服务端 5xx。认证失败、权限失败、参数错误、拒绝和响应格式错误不重试。

每次重试采用指数退避和随机抖动：

```text
delay = min(0.5 × 2^attempt + random(0, 0.25), 8s)
```

每次调度重试都会产生 `llm_retry_scheduled` 结构化日志，包含 Provider、标准错误码、当前次数、最大次数和等待时间，不记录 Prompt、API Key 或模型原始敏感错误。

## 5. 基础限流

限流状态放在 Redis，因此多个 API 容器共享同一计数。Lua 脚本在一次原子操作中完成 `INCR`、首次 `EXPIRE` 和 `TTL`，避免并发请求造成计数器没有过期时间。

身份键规则：

- 有 `X-User-ID`：按用户限流。
- 没有 `X-User-ID`：按客户端 IP 限流。

默认每 60 秒最多 60 个请求。超限返回 `429 RATE_LIMIT_EXCEEDED` 和 `Retry-After`。健康检查与指标端点豁免，测试环境自动跳过 Redis 限流。

Redis 故障策略可配置：

- `RATE_LIMIT_FAIL_OPEN=true`：继续服务，适合本地开发和优先可用场景。
- `RATE_LIMIT_FAIL_OPEN=false`：拒绝业务请求，适合优先保护昂贵上游的场景。

## 6. 并发控制

每个 API 进程持有一个 `asyncio.Semaphore`。许可从进入业务处理前取得，直到完整 ASGI 响应发送结束才释放，因此普通 JSON 响应和 SSE 流都不会提前释放并发名额。

超过 `REQUEST_MAX_CONCURRENCY` 后，请求最多等待 `REQUEST_CONCURRENCY_WAIT_SECONDS`；仍无名额则返回 `503 SERVER_BUSY`。健康检查和指标端点不占名额。

这个控制是单进程的。总并发上限约为：

```text
API 进程数 × REQUEST_MAX_CONCURRENCY
```

模型调用还有独立的 `LOCAL_QWEN_MAX_CONCURRENCY` 或 `OPENAI_MAX_CONCURRENCY`，通常应比 HTTP 上限更小。

## 7. 日志与请求追踪

客户端可以传入 `X-Request-ID`；未传时服务生成 UUID。ID 通过 `ContextVar` 在同一异步任务链中传播，并同时出现在：

- `X-Request-ID` 响应头。
- 成功响应和错误响应 JSON。
- 访问日志、Provider 重试日志和异常日志。

访问日志记录 method、路由模板、状态码、延迟和客户端 IP。使用路由模板而不是实际 ID 路径，防止日志与指标标签产生无界基数。日志格式化器会递归遮盖 authorization、cookie、API key、password 和 token。

## 8. 监控基础

`GET /metrics` 输出 Prometheus text exposition format：

| 指标 | 类型 | 含义 |
|---|---|---|
| `llm_backend_http_requests_total` | Counter | 按 method、route、status 统计请求量 |
| `llm_backend_http_request_duration_seconds` | Histogram | 按 method、route 统计延迟分布 |
| `llm_backend_http_requests_in_progress` | Gauge | 当前进程在途 HTTP 请求 |
| `llm_backend_request_rejections_total` | Counter | timeout、rate_limit、concurrency 拒绝量 |

第一版使用进程内指标注册表，适合单进程容器模型。若未来一个容器启动多个 Uvicorn Worker，需要让 Prometheus 分别抓取各进程，或换用支持 multiprocess mode 的指标库。

## 9. 自动化测试

执行命令：

```bash
.venv/bin/pytest --cov=app --cov-report=term-missing
```

结果：

```text
65 passed
应用总体覆盖率：92%
```

新增覆盖包括：超时 504、并发 503、限流 429、`Retry-After`、Redis fail-open/fail-closed、请求追踪头、Prometheus 路由模板标签与 Histogram。

## 10. 当前边界

- 当前限流是固定窗口，窗口边界处可能出现短时双倍流量；更平滑的需求可改为 Redis 滑动窗口或令牌桶。
- 限流身份仍依赖开发期 `X-User-ID`；接入正式 JWT 后应改用已验证的用户/租户 ID。
- 指标是单进程内存状态，进程重启后清零，这是 Prometheus Counter 的正常采集模型。
- 目前没有接入 Grafana Dashboard、告警规则和 OpenTelemetry 分布式 Trace；这些属于部署平台集成，不影响本阶段监控基础。
- Phase 8 才执行从零 Docker 启动、迁移、真实 API 和 README 的最终整体验收。
