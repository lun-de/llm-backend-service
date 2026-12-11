# 生产错误日志收集系统接入说明

## 1. 已落地的 Agent 侧能力

本次改造在 `app/integrations` 中增加了两个可复用适配层：

- `app/integrations/credit_log`：Carbon 异步查询、Skill mapping 查询构造、日志归一化、SHA-256 指纹和 reduce 归集。
- `app/integrations/mcp`：streamable HTTP JSON-RPC MCP 客户端，以及 `error_collection` 领域方法。

`app/services/error_patrol_service.py` 编排流程为：

```text
Carbon 查询 → 平台 reduce 行解析 → observed_count 累加 → 指纹归集
→ error_search → error_ingest(PENDING) → 等待人工 review
```

Carbon 的一条 reduce 行如果带 `@count=1848`，最终写入的 `observedCount` 仍然是 `1848`，不会被错误地当成 1。指纹使用完整 SHA-256 64 位十六进制值，和错误收集服务当前的 64 字符校验一致。

错误收集工具已经注册为受控 Agent Tools（只有 `ERROR_COLLECTION_ENABLED=true` 时才注册）：

| Tool | 作用 | 权限/审批 |
|---|---|---|
| `error_collection_search` | 查询错误签名 | `error:read` |
| `error_collection_ingest` | 幂等提交 PENDING 错误 | `error:write` |
| `error_collection_review` | IGNORE/ACTION_REQUIRED | `error:review` + 人工审批 |
| `error_collection_event_search_unresolved` | 拉取未关闭事件 | `event:read` |
| `error_collection_event_search_completed` | 拉取已完成事件（RESOLVED/CLOSED） | `event:read` |
| `error_collection_event_get` | 获取明确事件详情和版本 | `event:read` |
| `error_collection_event_update` | 更新处理进展 | `event:update` |
| `error_collection_event_close` | 关闭事件 | `event:close` + 人工审批 |

模型无法通过自然语言猜测并关闭事件；关闭前必须由业务流程取得明确 `eventId`、最新 `expectedVersion`、关闭原因和解决方案。

## 2. Skill 复用方式

`CarbonQueryBuilder` 兼容现有 `credit-log-tool` 的 mapping JSON。可以把现有文件只读挂载到容器，并设置：

```dotenv
ERROR_COLLECTION_CARBON_MAPPING_PATH=/app/config/credit_collection_live_log_mapping.json
```

如果没有挂载 mapping，仍可直接传入已经审核过的完整 Carbon DSL（`CarbonQuery.query`），共享归集逻辑不受影响。

不要把 `/Users/delun.cai/.codex/skills` 作为生产运行时依赖；Skill 和 Agent 应分别安装/导入这个共享包，避免依赖 Codex 本机目录。

## 3. 本地配置

复制 `.env.example` 为 `.env`，至少配置：

```dotenv
ERROR_COLLECTION_ENABLED=true
ERROR_COLLECTION_MCP_URL=http://host.docker.internal:8080/mcp
ERROR_COLLECTION_MCP_TOKEN=<error_collection OpenAPI Token>
# Carbon 复用现有 credit-log Skill 的 Token 变量
CREDIT_LOG_TOKEN_ID=<Carbon ID token>
ERROR_COLLECTION_CARBON_HOST=https://credit.log.shopee.io
```

区域 Token 使用既有环境变量：`CREDIT_LOG_TOKEN_ID`、`CREDIT_LOG_TOKEN_TH`、`CREDIT_LOG_TOKEN_PH`、`CREDIT_LOG_TOKEN_SG`、`CREDIT_LOG_TOKEN_MY`、`CREDIT_LOG_TOKEN_BR`、`CREDIT_LOG_TOKEN_VN`、`CREDIT_LOG_TOKEN_MX`。缺失区域 Token 时客户端会明确失败，不会错误复用其他区域 Token。不要再创建 `ERROR_COLLECTION_CARBON_TOKEN_*` 这套重复变量。

容器中的 Agent 通过 `host.docker.internal:8080` 访问宿主机运行的 `error_collection`，不要在容器中配置 `localhost:8080`。

## 4. 日报和 Gmail

日报生成代码在 `app/services/oncall_report_service.py`，只查询 `OPEN/IN_PROGRESS/REOPENED`，并对列表结果按 `eventId` 有界补充 `event_get` 详情。邮件适配器在 `app/integrations/gmail/client.py`，发送 Gmail API `users/{userId}/messages/send`。

每天北京时间 18:00 的调度器为 `DailyReportScheduler`，仅在下面配置开启时由 FastAPI lifespan 启动：

```dotenv
ERROR_COLLECTION_REPORT_ENABLED=true
ERROR_COLLECTION_REPORT_TIMEZONE=Asia/Shanghai
ERROR_COLLECTION_REPORT_HOUR=18
ERROR_COLLECTION_REPORT_MINUTE=0
ERROR_COLLECTION_REPORT_RECIPIENT=your.name@example.com
ERROR_COLLECTION_GMAIL_ACCESS_TOKEN=<由 OAuth/Secret Manager 注入>
```

当前实现使用注入的 Gmail OAuth access token；生产环境应由 Secret Manager 或短期 token 刷新服务提供，不得写入源码、镜像或日志。

## 5. error_collection 服务必须同步的后端改造

Agent 侧已经发送 `observedCount`，但当前 Java `IngestRequestItem`/`IngestItem` 尚未接收并累加该字段，因此需要在 `/Users/delun.cai/workspace/error_collection` 完成以下改造：

1. `IngestRequestItem` 和 `IngestItem` 增加 `long observedCount`，默认值为 1，限制为 `1..2_000_000_000`。
2. `ErrorApplicationService.ingestOne()` 在成功插入 occurrence 后执行 `signature.occurrenceCount += observedCount`（或使用 Mapper 原子 `occurrence_count = occurrence_count + #{observedCount}`），重复幂等键不得再次累加。
3. `mcp-tools.json` 与 Java `McpServerController.tools()` 输出完整 `properties`/`required` Schema，尤其补充 `observedCount`、`reviewDecision` 和事件过滤字段。
4. 在 `ErrorApplicationService.review()`、`EventApplicationService.update()`、`EventApplicationService.close()` 入口强制检查 `OperatorContext.can(...)`：`error:review`、`event:update`、`event:close`；只在 Controller 外层校验是不够的。
5. `event_search_unresolved` 返回日报需要的 service/module/region/severity/fingerprint/occurrence count/最新样本/version；否则 Agent 只能为每个事件额外调用 `event_get`。

这几项涉及另一个工作区，当前会话未直接写入该 Java 项目；在获得该目录写权限后可按上述清单生成并应用补丁。

## 6. 验证

Agent 项目已增加并通过：

```bash
cd "/Users/delun.cai/Documents/New project/llm-backend-service"
.venv/bin/python -m pytest -q \
  tests/unit/test_credit_log_integration.py \
  tests/unit/test_error_patrol_service.py \
  tests/unit/test_oncall_report_service.py \
  tests/unit/test_config.py \
  tests/unit/test_tool_registry.py \
  tests/unit/test_tool_executor.py
```

不配置真实 Token 时不要调用线上 Carbon 或 Gmail；可以用 Mock HTTP 验证 JSON-RPC、重试、幂等和错误映射。

