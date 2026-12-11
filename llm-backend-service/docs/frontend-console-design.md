# LLM Backend Service 前端运检控制台设计（V1）

> 实施状态：FE-1 工程骨架已创建于 `/Users/delun.cai/Documents/New project/web-console`；后端已增加 `error_collection_patrol` Tool，后续 FE-2 可直接联调 Agent SSE。

## 1. 目标

提供一个本地可部署的 Web 控制台，让用户直接输入自然语言完成：

- 普通 Agent 对话和流式输出；
- 线上错误日志巡检意图确认；
- Carbon 日志拉取、归集结果查看；
- 错误签名人工审核；
- 未关闭事件查询、更新和关闭审批；
- 值班日报预览和发送；
- RAG 知识库问答和来源查看。

浏览器只访问 LLM Backend Service，不能直接访问 Carbon、error_collection MCP 或 Gmail API。所有 Token、权限和审批仍由后端控制。

## 2. 技术选型

建议新增目录：

```text
web-console/
├── src/
│   ├── app/                 # 路由、布局、全局 Provider
│   ├── pages/               # 页面级模块
│   ├── features/            # 运检、Agent、事件、日报等业务模块
│   ├── components/          # 通用 UI 组件
│   ├── api/                 # HTTP/SSE 客户端和类型
│   ├── stores/              # Zustand UI 状态
│   └── styles/
├── Dockerfile
├── nginx.conf
├── package.json
└── vite.config.ts
```

技术栈：

- React + TypeScript + Vite；
- Ant Design：表格、抽屉、审批弹窗、时间选择器；
- TanStack Query：服务端数据缓存、分页和失效刷新；
- Zustand：当前任务、侧边栏、用户偏好等轻量 UI 状态；
- `fetch` + `ReadableStream`：实现现有 POST SSE 接口，不能使用只支持 GET 的原生 `EventSource`；
- `react-markdown` + 安全配置：渲染 Agent 和日报 Markdown，日志内容默认按不可信文本处理。

## 3. 页面信息架构

```text
运检控制台
├── 运检助手          # 自然语言入口，默认首页
├── 任务中心          # Agent/Workflow/Multi-Agent 任务
├── 错误签名          # 查询、筛选、人工审核
├── 未关闭事件        # OPEN/IN_PROGRESS/REOPENED
├── 值班日报          # 预览、复制、发送
├── RAG 知识库        # 知识库、文档、检索问答
└── 系统与权限        # 当前身份、工具、审批、审计
```

### 3.1 运检助手

首页采用三栏布局：

```text
┌────────────┬──────────────────────────────┬─────────────────┐
│ 会话/模板   │ 自然语言输入与回答            │ 执行详情/审批     │
│             │ 流式回答                      │ Tool Timeline    │
│             │                                │ 错误样本摘要      │
└────────────┴──────────────────────────────┴─────────────────┘
```

输入示例：

- “查询今天 00:00 到现在 ID 区 backstage 的 ERROR，归集后提交错误收集系统。”
- “查看当前所有 HIGH 且未关闭的事件，生成今天的值班日报预览。”
- “这个错误签名应该忽略，原因是已知幂等冲突。”

发送后显示：

1. 用户原始请求；
2. Agent 当前步骤；
3. 工具调用名称、参数摘要和耗时；
4. Carbon 查询范围；
5. 归集后的错误数量与 `observedCount`；
6. 新增签名、已有签名、待人工审核项；
7. 最终回答和下一步按钮。

危险操作（review、event update、event close）必须显示审批卡片，用户点击确认后才继续。

### 3.2 任务中心

使用现有 Agent API 展示：

- 状态：`queued/running/completed/failed/cancelled`；
- 当前步骤、工具调用次数、Token 使用量；
- 任务事件时间线；
- 取消任务；
- SSE 断线后通过事件分页恢复。

### 3.3 错误签名

表格字段：

| 字段 | 说明 |
|---|---|
| Fingerprint | 64 位 SHA-256 指纹 |
| 服务/模块 | 错误来源 |
| 区域 | ID、TH、SG 等 |
| 严重级别 | ERROR/HIGH 等 |
| Occurrence Count | Carbon reduce 后的真实数量 |
| Review Decision | PENDING/IGNORE/ACTION_REQUIRED |
| 首次/最近出现 | 时间范围 |
| 关联事件 | 是否已经创建事件 |

操作：查看详情、审核忽略、标记需要处理、跳转关联事件。浏览器不能自行拼接 fingerprint 或 eventId。

### 3.4 未关闭事件

默认筛选：`OPEN`、`IN_PROGRESS`、`REOPENED`。

详情抽屉显示：服务、模块、区域、严重级别、关联错误、最新样本、处理历史、负责人、版本号。

关闭流程：

```text
列表候选
→ event_get 获取最新 version
→ 用户填写 closeReason/resolution/evidence
→ 二次确认
→ event_close(expectedVersion)
→ 版本冲突则刷新详情，不覆盖其他人的更新
```

### 3.5 值班日报

提供：

- 报告日期和时区（固定 `Asia/Shanghai`）；
- 未关闭事件数量；
- 高风险事件摘要；
- Markdown 预览；
- 复制 Markdown；
- 手动发送 Gmail；
- 显示上次自动发送时间和结果。

自动发送仍由后端每天北京时间 18:00 执行，前端只负责预览和手动触发。

## 4. 前端 API 映射

### 4.1 第一版直接复用的现有接口

| 前端能力 | 后端接口 |
|---|---|
| Agent 普通执行 | `POST /api/v1/agents/run` |
| Agent 流式执行 | `POST /api/v1/agents/run/stream` |
| 任务详情 | `GET /api/v1/agents/tasks/{taskId}` |
| 任务事件分页 | `GET /api/v1/agents/tasks/{taskId}/events` |
| 取消任务 | `POST /api/v1/agents/tasks/{taskId}/cancel` |
| 当前工具 | `GET /api/v1/tools` |
| 当前身份 | `GET /api/v1/security/me` |
| 当前权限 | `GET /api/v1/security/permissions` |
| 审批列表 | `GET /api/v1/security/approvals` |
| RAG 问答 | `POST /api/v1/rag/chat` / `chat/stream` |
| 知识库 | `/api/v1/knowledge-bases/*` |

### 4.2 建议新增的后端 Facade 接口

为了让前端不直接理解 MCP JSON-RPC，建议新增：

```text
POST /api/v1/error-collection/patrol
GET  /api/v1/error-collection/signatures
POST /api/v1/error-collection/signatures/{id}/review
GET  /api/v1/error-collection/events
GET  /api/v1/error-collection/events/{id}
PATCH /api/v1/error-collection/events/{id}
POST /api/v1/error-collection/events/{id}/close
GET  /api/v1/error-collection/reports/daily/preview
POST /api/v1/error-collection/reports/daily/send
```

其中 `POST /patrol` 可以有两种模式：

- 自然语言模式：交给 Agent Runtime 解析并流式返回；
- 结构化模式：前端传 region、module、startTime、endTime、dryRun，便于重试和审计。

真正执行 Carbon 的工具应新增为 `error_collection_patrol`，由 Agent 调用 `ErrorPatrolService`；当前代码还没有完成这一步注册，这是前端联调前的后端前置项。

## 5. Agent 流式客户端设计

因为现有接口是 `POST /api/v1/agents/run/stream`，前端使用：

```text
fetch(POST)
→ response.body.getReader()
→ 解析 SSE 的 id/event/data
→ 按 sequence 去重
→ 更新任务时间线
```

断线策略：

1. 保存 `taskId` 和最后的 `sequence`；
2. 重新请求 `GET /tasks/{taskId}/events?after_sequence=lastSequence`；
3. 任务未终态时继续轮询或重新建立流；
4. 浏览器刷新后从任务中心恢复。

## 6. 权限和安全设计

- 开发环境仅允许显式 `X-User-ID`；生产使用 Bearer Token。
- Carbon Token、MCP Token、Gmail OAuth Token 永不进入前端环境变量。
- 前端只显示后端过滤后的工具和审批，不根据按钮隐藏代替权限校验。
- 工具输出、日志、错误样本全部按不可信文本渲染，禁止原始 HTML。
- `eventId`、`expectedVersion` 必须来自后端响应，不能由 LLM 或前端猜测。
- 所有危险操作显示操作人、原因、影响范围和幂等请求 ID。
- 全局展示 `request_id`，方便从页面跳转到后端日志。

## 7. Docker 部署设计

新增 `web-console` 服务：

```text
Browser :3000
   ↓ Nginx /api 反向代理
API :8000
   ↓
PostgreSQL / Redis / Ollama / error_collection
```

前端镜像只包含静态资源和 Nginx，不放任何后端密钥。Nginx 将 `/api/*` 代理到 `http://api:8000/api/*`，这样浏览器不需要跨域配置。

## 8. 分阶段实施计划

### Phase FE-1：工程骨架

- React/Vite/TypeScript；
- 路由、布局、主题、API Client；
- Docker/Nginx；
- 登录身份和全局错误处理。

产物：可启动的空控制台、健康检查和基础导航。

### Phase FE-2：自然语言 Agent 工作台

- Agent 输入框；
- `/agents/run/stream` SSE；
- 任务时间线；
- 取消、重连、事件分页；
- 工具调用详情。

产物：可以在页面中完成现有 Agent、RAG 和工具调用。

### Phase FE-3：错误运检控制台

- `error_collection_patrol` 后端 Tool/API；
- Carbon 查询范围确认；
- 归集结果和 `observedCount` 展示；
- PENDING 错误签名列表。

产物：自然语言完成一次线上错误巡检并提交错误收集系统。

### Phase FE-4：审核和事件治理

- 签名审核；
- 未关闭事件；
- 版本冲突刷新；
- HITL 审批卡片和审计记录。

### Phase FE-5：日报和生产验收

- 日报预览/手动发送；
- 自动发送状态；
- 权限、XSS、SSE 重连、错误恢复测试；
- Docker Compose 联调。

## 9. 验收场景

1. 输入“查询今天 ID 区 backstage ERROR”，页面先展示解析出的区域、模块、时间范围，请用户确认后执行。
2. Carbon reduce 返回 `1848` 时，页面显示 `observedCount=1848`。
3. 新错误签名进入 `PENDING`，页面出现“需要人工审核”，不会自动创建事件。
4. 用户确认 `ACTION_REQUIRED` 后，页面显示新建/重开事件结果。
5. 关闭事件前如果版本已变化，页面提示刷新，不覆盖他人修改。
6. SSE 断线后刷新页面，任务时间线不重复、不丢失。
7. 未配置 MCP/Gmail Token 时，页面显示配置缺失，不泄露任何凭证。

