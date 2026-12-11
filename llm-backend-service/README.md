# LLM Backend Service

基于 FastAPI、PostgreSQL、pgvector 和 Redis 的异步 LLM 后端服务。项目已完成 Phase 1—14，包含本地 Ollama Qwen、RAG、Agent Runtime、Memory、LangGraph Workflow、Multi-Agent，以及统一 Security Context、RBAC/ABAC、Tool/RAG 安全、Tenant 隔离、敏感数据保护、高风险审批和防篡改安全审计。

## Requirements

- Python 3.12.12（与本机安装版本一致）
- Docker with Compose (Docker Desktop or Colima)
- Ollama 0.40+，并已下载 `qwen3:8b` 和 `qwen3-embedding:0.6b`

## Docker quick start

```bash
cp .env.example .env
ollama pull qwen3:8b
ollama pull qwen3-embedding:0.6b
# 如果 Ollama App 没有自动启动后台服务，请另开终端运行：ollama serve
docker compose up --build -d
curl http://localhost:8000/api/v1/health/ready
docker compose logs -f api
```

API 容器会等待 PostgreSQL 和 Redis，通过 `host.docker.internal:11434` 访问宿主机 Ollama，执行 `alembic upgrade head` 后启动 Uvicorn。默认 Provider 是 `local_qwen`，不需要 OpenAI Key。若切换为 `openai`，才需要配置 `OPENAI_API_KEY`。

前端控制台由 `web-console` 服务提供，默认映射宿主机 `3000` 端口，浏览器访问 `http://localhost:3000`。如需更换端口，在 `.env` 中设置 `WEB_CONSOLE_PORT`，例如 `WEB_CONSOLE_PORT=3100`。

若启用线上错误日志巡检，MCP Token 只配置在后端 `.env`，不要放进 `web-console/.env`：

```dotenv
ERROR_COLLECTION_ENABLED=true
ERROR_COLLECTION_MCP_URL=http://host.docker.internal:8080/mcp
ERROR_COLLECTION_MCP_TOKEN=<error_collection 创建返回的 rawToken>
# Carbon 继续复用现有 credit-log Skill 的变量：
# CREDIT_LOG_TOKEN_ID=...
# CREDIT_LOG_TOKEN_TH=...
```

`ERROR_COLLECTION_MCP_TOKEN` 是错误收集系统的 OpenAPI/MCP Token；`CREDIT_LOG_TOKEN_*` 是 Carbon 日志查询凭证，两者不要混用。Token 创建后只会返回一次明文，使用 Secret Manager 或本地 `.env` 保存，禁止提交 Git、写入前端变量或打印日志。

Stop the stack without deleting data:

```bash
docker compose down
```

## Local development

```bash
python3.12 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
pytest --cov=app
```

Use `.env.example` as the configuration reference. Never commit `.env` or API keys.

## Endpoints

- `GET /api/v1/health/live`: process liveness only
- `GET /api/v1/health/ready`: PostgreSQL and Redis readiness
- `GET /api/v1/health`: compatibility readiness endpoint
- `POST /api/v1/conversations`: create a conversation
- `GET /api/v1/conversations`: list the current user's conversations
- `GET /api/v1/conversations/{id}`: fetch history
- `DELETE /api/v1/conversations/{id}`: delete a conversation and its messages
- `POST /api/v1/chat`: persistent non-streaming chat
- `POST /api/v1/chat/stream`: persistent SSE streaming chat
- `POST /api/v1/chat/tool`: 允许模型调用后端受控工具并返回最终回答
- `POST /api/v1/chat/structured`: 返回严格的 `OrderAnalysis` 结构化结果
- `GET /api/v1/tools`: 查询当前用户可用的工具 Schema
- `POST /api/v1/knowledge-bases`: 创建知识库
- `GET /api/v1/knowledge-bases`: 查询自己的知识库
- `GET /api/v1/knowledge-bases/{id}`: 查询知识库详情
- `DELETE /api/v1/knowledge-bases/{id}`: 删除知识库及其文档
- `POST /api/v1/knowledge-bases/{id}/documents`: 上传并同步解析文档
- `GET /api/v1/knowledge-bases/{id}/documents`: 查询知识库文档
- `GET /api/v1/documents/{id}`: 查询文档和处理状态
- `GET /api/v1/documents/{id}/chunks`: 按顺序查询文档 Chunk
- `DELETE /api/v1/documents/{id}`: 删除文档和原始文件
- `POST /api/v1/documents/{id}/reprocess`: 重新解析原始文件
- `POST /api/v1/retrieval/search`: 无状态向量检索，支持 Top-K、阈值和白名单过滤
- `POST /api/v1/rag/chat`: 无状态 RAG 普通问答，返回回答、真实来源、Usage 和分阶段耗时
- `POST /api/v1/rag/chat/stream`: 无状态 RAG SSE 问答，依次返回检索、文本增量和最终结果
- `POST /api/v1/rag/evaluation`: 有上限的 RAG 批量评估，返回逐题结果和聚合指标
- `GET /metrics`: Prometheus text format 基础监控指标
- `GET /api/v1/security/me`: 当前可信安全上下文
- `GET /api/v1/security/permissions`: 当前主体的数据库权威权限
- `POST /api/v1/security/authorize`: 对当前主体执行确定性授权检查
- `GET|POST /api/v1/security/policies`: 查询或创建安全策略
- `PUT /api/v1/security/policies/{id}`: 版本化更新安全策略
- `GET /api/v1/security/approvals`: 查询当前 Tenant 的安全审批
- `GET /api/v1/security/audits`: 查询脱敏审计并验证 Hash Chain
- `GET /api/v1/security/events`: 查询安全事件
- `POST /api/v1/security/scan`: 敏感数据扫描与脱敏
- `GET /docs`: Swagger UI

Until a real identity provider is integrated, development and test environments use
`X-User-ID`; if omitted, `DEV_DEFAULT_USER_ID` is used. This mechanism is deliberately
disabled when `APP_ENV=production`.

```bash
curl -X POST http://localhost:8000/api/v1/conversations \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{"title":"My chat"}'
```

The detailed architecture is in [docs/phase-1-architecture.md](docs/phase-1-architecture.md).
For a Chinese, request-by-request walkthrough of the codebase, see
[docs/code-reading-guide.md](docs/code-reading-guide.md).
Phase 5 的设计、测试和 Ollama 实机结果见
[docs/phase-5-report.md](docs/phase-5-report.md)。
Phase 6 的设计、校验和结构化输出实机结果见
[docs/phase-6-report.md](docs/phase-6-report.md)。
Phase 7 的超时、重试、限流、并发和监控设计见
[docs/phase-7-report.md](docs/phase-7-report.md)。
Phase 8 的全量测试、迁移、Docker 和真实 Qwen 最终验收见
[docs/phase-8-report.md](docs/phase-8-report.md)。
Phase 9.1 的 RAG 架构基线见
[docs/phase-9.1-rag-architecture.md](docs/phase-9.1-rag-architecture.md)，Phase 9.2 实现与边界见
[docs/phase-9.2-report.md](docs/phase-9.2-report.md)，Phase 9.3 Chunk 设计与验证见
[docs/phase-9.3-report.md](docs/phase-9.3-report.md)，Phase 9.4 Embedding 与 pgvector 设计见
[docs/phase-9.4-report.md](docs/phase-9.4-report.md)，Phase 9.5 Retrieval 检索设计与验收见
[docs/phase-9.5-report.md](docs/phase-9.5-report.md)，Phase 9.6 Rerank 与 Context Builder 见
[docs/phase-9.6-report.md](docs/phase-9.6-report.md)，Phase 9.7 无状态问答 API 与实机验收见
[docs/phase-9.7-report.md](docs/phase-9.7-report.md)，Phase 9.8 Evaluation 与最终验收见
[docs/phase-9.8-report.md](docs/phase-9.8-report.md)。Phase 10.1 的 Agent Runtime 架构审查、
Agent Loop、ReAct、Planning、状态、事件、数据库与 API 设计见
[docs/phase-10.1-agent-architecture.md](docs/phase-10.1-agent-architecture.md)。
Phase 10.2 的 Agent Core、不可变 State、统一状态机和事件安全实现见
[docs/phase-10.2-report.md](docs/phase-10.2-report.md)。
Phase 10.3 的 Agent Runtime、Function Calling Loop、总超时和主动取消实现见
[docs/phase-10.3-report.md](docs/phase-10.3-report.md)。
Phase 10.4 的 ReAct Strategy、安全 Prompt、Action/Observation 与多轮动态决策见
[docs/phase-10.4-report.md](docs/phase-10.4-report.md)。
Phase 10.5 的 BaseTool、Registry 权限筛选、注册校验和严格 Tool Schema 见
[docs/phase-10.5-report.md](docs/phase-10.5-report.md)。
Phase 10.6 的统一 Tool Execution Policy、真实耗时、受控并发、结果脱敏和大小限制见
[docs/phase-10.6-report.md](docs/phase-10.6-report.md)。
Phase 10.7 的订单/对账业务 Service、明确 Mock Repository 和真实 RAG `knowledge_search` 见
[docs/phase-10.7-report.md](docs/phase-10.7-report.md)。
Phase 10.8 的结构化 Planner、DAG/条件、失败策略、重试与有限重规划见
[docs/phase-10.8-report.md](docs/phase-10.8-report.md)。
Phase 10.9 的 Planning Runtime、多步骤依赖执行、条件分支、有限重试与结果汇总见
[docs/phase-10.9-report.md](docs/phase-10.9-report.md)。
Phase 10.10 的 Agent State、执行事件、用户隔离、事务和安全恢复门禁见
[docs/phase-10.10-report.md](docs/phase-10.10-report.md)。
Phase 10.11 的 Agent API、SSE、任务查询、事件分页与取消见
[docs/phase-10.11-report.md](docs/phase-10.11-report.md)。
Phase 10.12 的综合场景、覆盖率、真实 Docker/Ollama 验收和 Phase 10 最终结论见
[docs/phase-10.12-final-report.md](docs/phase-10.12-final-report.md)。
Phase 11.1 的 Agent Memory 真实架构审查、四类状态边界、存储/检索/安全方案与
Phase 11.2—11.9 实施计划见
[docs/phase-11.1-memory-architecture.md](docs/phase-11.1-memory-architecture.md)。
Phase 11.2 的 Memory Core、用户隔离数据模型、512 维 pgvector/全文索引、
Alembic 迁移和真实 PostgreSQL 验收见
[docs/phase-11.2-report.md](docs/phase-11.2-report.md)。
Phase 11.3 的多轮 Memory Extraction、严格结构化输出、来源/Evidence 校验、
安全预过滤及真实 Ollama Qwen 验收见
[docs/phase-11.3-report.md](docs/phase-11.3-report.md)。
Phase 11.4 的 Memory Classification、独立重要性/置信度策略、短长期决策、
敏感信息门禁、TTL 及冲突识别见
[docs/phase-11.4-report.md](docs/phase-11.4-report.md)。
Phase 11.5 的短期/长期 Memory Storage、512 维 Embedding、全文索引、
事务一致性、乐观锁、逻辑删除和生命周期管理见
[docs/phase-11.5-report.md](docs/phase-11.5-report.md)。
Phase 11.6 的关键词/pgvector/混合 Memory Retrieval、数据库级权限过滤、
归一化排序、Top-K、最低阈值和真实 Ollama 验收见
[docs/phase-11.6-report.md](docs/phase-11.6-report.md)。
Phase 11.7 的 MemoryManager、语义去重、冲突确认、Supersede 历史链、
用户设置、审计、删除索引一致性和生命周期管理见
[docs/phase-11.7-report.md](docs/phase-11.7-report.md)。
Phase 11.8 的 MemoryContextBuilder、Agent 执行前后 Hook、同步/流式 Runtime 集成、
五轮记忆场景、低基数指标和真实 Ollama/PostgreSQL 验收见
[docs/phase-11.8-report.md](docs/phase-11.8-report.md)。
Phase 11.9 的 Memory API、综合/安全/场景测试、覆盖率、Docker HTTP 最终验收和
Enterprise Agent Memory System V1.0 结论见
[docs/phase-11.9-final-report.md](docs/phase-11.9-final-report.md)。

Phase 14 的统一安全架构、API、部署要求与最终验收结果见：

- [docs/security-architecture.md](docs/security-architecture.md)
- [docs/security-api.md](docs/security-api.md)
- [docs/security-deployment.md](docs/security-deployment.md)
- [docs/phase-14-final-report.md](docs/phase-14-final-report.md)

## Phase 11 Memory API

创建一条用户级偏好：

```bash
curl -X POST http://localhost:8000/api/v1/memories \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{
    "memory_type": "preference",
    "memory_scope": "user",
    "content": "查询订单时默认使用昨天作为业务日期"
  }'
```

检索自己的 Memory：

```bash
curl -X POST http://localhost:8000/api/v1/memories/search \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{"query":"订单默认日期","mode":"hybrid","scopes":["user"]}'
```

查看 Memory 和用户设置：

```bash
curl -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/memories
curl -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/memories/settings
```

开发环境使用 `X-User-ID`；生产环境不会信任该 Header，必须接入真实身份系统。

## Phase 9.2—9.4 文档摄取、切分与向量化

创建知识库并上传文档：

```bash
curl -X POST http://localhost:8000/api/v1/knowledge-bases \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{"name":"本地知识库","description":"Phase 9 测试资料"}'

curl -X POST http://localhost:8000/api/v1/knowledge-bases/替换为知识库ID/documents \
  -H 'X-User-ID: dev-user' \
  -F 'file=@/绝对路径/说明.md'
```

上传请求内会同步完成安全落盘、解析、切分、Embedding 和 pgvector 持久化，成功状态为 `ready`。Embedding 由 Ollama 的 `qwen3-embedding:0.6b` 原生输出 512 维向量，应用不会截断高维向量。默认限制 10 MiB，仅接受 PDF、UTF-8 Markdown 和 UTF-8 TXT；扫描版 PDF 暂不包含 OCR。原始文件在 Docker 命名卷 `document_data` 中持久化。可以用 `/retrieval/search` 只查看召回结果，也可以用 `/rag/chat` 或 `/rag/chat/stream` 生成带真实来源的最终回答。

Embedding 配置：

```dotenv
RAG_EMBEDDING_PROVIDER=local_qwen
RAG_EMBEDDING_BASE_URL=http://127.0.0.1:11434/v1
DOCKER_RAG_EMBEDDING_BASE_URL=http://host.docker.internal:11434/v1
RAG_EMBEDDING_MODEL=qwen3-embedding:0.6b
RAG_EMBEDDING_DIMENSION=512
RAG_EMBEDDING_BATCH_SIZE=32
```

从 Phase 9.3 升级时，旧 Chunk 会无损保留，向量暂时为空；对旧文档调用 `POST /api/v1/documents/{id}/reprocess` 后会原子生成完整向量并进入 `ready`。

创建知识库时可以冻结 Chunk 配置：

```json
{
  "name": "产品手册",
  "chunk_strategy": "sliding_window",
  "chunk_size": 500,
  "chunk_overlap": 50
}
```

`chunk_strategy` 支持 `fixed_size`、`sliding_window` 和 `paragraph`。查看切分结果：

```bash
curl http://localhost:8000/api/v1/documents/替换为文档ID/chunks \
  -H 'X-User-ID: dev-user'
```

## Phase 9.5 向量检索

`POST /api/v1/retrieval/search` 会先使用当前知识库的 Embedding Profile 生成 Query Embedding，再由 PostgreSQL pgvector 使用 cosine distance 原生完成过滤、排序和候选集限制。应用层只接收候选结果并执行 similarity threshold 与最终 Top-K 截断，不会把全库向量加载进 Python。

```bash
curl -X POST http://localhost:8000/api/v1/retrieval/search \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{
    "knowledge_base_id":"替换为知识库ID",
    "query":"如何重置设备？",
    "top_k":5,
    "similarity_threshold":0.25,
    "document_ids":[],
    "metadata_filter":{
      "file_type":"markdown",
      "section":"设备重置"
    }
  }'
```

`metadata_filter` 只接受 `file_type`、`page_number` 和 `section`，不接受任意 SQL 或 JSONPath。接口只允许检索当前 `X-User-ID` 所属的知识库；无匹配结果时正常返回 `200` 和空 `results`。默认没有配置真实 Rerank，因此响应明确返回 `rerank_status=skipped`、`rerank_provider=none`、`rerank_score=null`，并保留 `original_rank` 与 `reranked_rank`，不会用 Mock 冒充线上能力。

默认检索配置：

```dotenv
RAG_RETRIEVAL_DEFAULT_TOP_K=5
RAG_RETRIEVAL_MAX_TOP_K=50
RAG_RETRIEVAL_OVERSAMPLE_FACTOR=3
RAG_RETRIEVAL_DEFAULT_SIMILARITY_THRESHOLD=0.25
```

## Phase 9.6 Rerank 与 Context Builder

Reranker 使用独立 `BaseReranker` 契约。当前部署默认使用 `NoOpReranker`，保持向量检索顺序并明确标记跳过；测试 Mock 只存在于测试代码中。接入真实外部 Rerank 服务时，需要实现同一异步接口，返回可追溯的原始排名、最终排名和真实分数，不能从客户端接受任意 Provider 类名。

Context Builder 会按最终相关性顺序装入完整 Chunk，按 `chunk_id` 和规范化正文去重，为来源分配后端生成的 `[S1]`、`[S2]`，并保留 document、filename、chunk、页码和章节映射。单个来源无法完整放入预算时会整体省略，不截断成无法追溯的半个引用块。

Prompt Builder 将系统规则、问题、来源标签和输出预留一起计入预算，并把文档中的角色设定、命令和提示词明确视为不可信数据。Phase 9.7 的 RAG Service 使用该 Prompt 调用模型，并在响应发出前校验引用。

```dotenv
RAG_RERANK_PROVIDER=none
RAG_CONTEXT_TOKEN_BUDGET=6000
RAG_CONTEXT_OUTPUT_TOKEN_RESERVE=1024
RAG_CONTEXT_EXCERPT_CHARS=300
```

## Phase 9.7 无状态 RAG 问答

普通问答示例：

```bash
curl -X POST http://localhost:8000/api/v1/rag/chat \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{
    "knowledge_base_id":"替换为知识库ID",
    "question":"如何重置设备？",
    "top_k":5,
    "similarity_threshold":0.25
  }'
```

流式问答使用相同请求结构：

```bash
curl -N -X POST http://localhost:8000/api/v1/rag/chat/stream \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{
    "knowledge_base_id":"替换为知识库ID",
    "question":"如何重置设备？"
  }'
```

SSE 事件顺序为 `rag_start` → `retrieval_completed` → 零个或多个 `content_delta` → `rag_end`；模型阶段失败时以 `error` 结束。RAG 请求不接受 `conversation_id`，不会创建 Conversation 或 Message，只有实际调用模型时才把 Usage 写入 `llm_request_log`，且日志的 `conversation_id` 为空。

检索不到可用 Chunk，或 Context 预算无法装入任何完整 Chunk 时，服务直接返回 `知识库中没有找到足够依据。`，`model=null`、`sources=[]`、Usage 全 0，且不会调用 Qwen。回答中的 `[S#]` 只能引用本次 Context 的真实 Chunk；未知编号会在普通响应和 SSE 增量中被后端删除，`sources` 也只来自后端保存的来源映射。

当前未配置真实 Rerank 服务，因此响应明确返回 `rerank_status=skipped` 和 `rerank_provider=none`，不会使用 Mock 冒充。

## Phase 9.8 RAG Evaluation

评估接口支持二选一：提交有限的 inline `cases`，或提交受控目录中的 `dataset_name`。每个 case 至少提供一种期望目标：真实 `expected_chunk_ids`、`expected_document_ids`，或适合可重复 fixture 的 `expected_content_markers`。

```bash
curl -X POST http://localhost:8000/api/v1/rag/evaluation \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{
    "knowledge_base_id":"替换为知识库ID",
    "top_k":5,
    "similarity_threshold":0.1,
    "cases":[{
      "case_id":"reset",
      "question":"如何重置设备？",
      "expected_content_markers":["蓝色重置按钮 8 秒"],
      "reference_answer":"长按蓝色重置按钮 8 秒。"
    }]
  }'
```

服务对同一次线上 RAG 调用返回的检索轨迹计算 `Recall@K`、`Hit Rate@K`、MRR、Citation Validity 和 Citation Source Accuracy。默认最多 20 个 case，且继续执行知识库 owner 校验。命名数据集只能从 `RAG_EVALUATION_DATASET_ROOT` 读取，名称不接受路径分隔符。

Answer Relevance、Faithfulness 和 Citation Support 需要真实 Judge。当前没有配置 Judge Provider，所以响应明确返回 `judge_status=not_evaluated`、分数为 `null`，不会用词面规则或 Mock 冒充模型评审。引用真实也不代表对应论断一定忠实。

使用内置小型语料、真实 Ollama Embedding/Qwen 自动运行并清理临时知识库：

```bash
.venv/bin/python scripts/run_rag_evaluation.py \
  --output /tmp/rag-evaluation.json
```

评估配置：

```dotenv
RAG_EVALUATION_DATASET_ROOT=data/rag_evaluation
RAG_EVALUATION_MAX_CASES=20
```

## 工程化保护配置

```dotenv
REQUEST_TIMEOUT_SECONDS=120
REQUEST_MAX_CONCURRENCY=100
REQUEST_CONCURRENCY_WAIT_SECONDS=1
RATE_LIMIT_ENABLED=true
RATE_LIMIT_REQUESTS=60
RATE_LIMIT_WINDOW_SECONDS=60
RATE_LIMIT_FAIL_OPEN=true
METRICS_ENABLED=true
```

- 普通 HTTP 请求超过总处理时间后返回 `504 REQUEST_TIMEOUT`；SSE 流式聊天由 Provider 自身超时控制。
- 单进程同时处理的业务请求超过上限时，等待指定时间后返回 `503 SERVER_BUSY`。
- Redis 固定窗口按 `X-User-ID` 限流；无用户 Header 时按客户端 IP。超限返回 `429 RATE_LIMIT_EXCEEDED` 和 `Retry-After`。
- 健康检查和 `/metrics` 不占用业务并发配额，也不参与限流，避免过载时失去可观测性。
- `RATE_LIMIT_FAIL_OPEN=true` 表示 Redis 故障时继续服务并记录异常；生产环境若更重视上游保护可以设为 `false`。

查看指标：

```bash
curl http://localhost:8000/metrics
```

## 本机 Ollama Qwen 配置

宿主机直接运行服务时：

```dotenv
LLM_PROVIDER=local_qwen
LOCAL_QWEN_BASE_URL=http://127.0.0.1:11434/v1
LOCAL_QWEN_MODEL=qwen3:8b
LOCAL_QWEN_REASONING_EFFORT=none
```

Docker 场景使用独立变量，避免把容器内的 `127.0.0.1` 误认为宿主机：

```dotenv
DOCKER_LOCAL_QWEN_BASE_URL=http://host.docker.internal:11434/v1
```

Qwen3 默认关闭 thinking，使工具选择和最终文本共用的输出预算更可控。普通聊天、SSE 和工具聊天都走 Ollama 的 OpenAI-compatible `/v1/responses`。

如需切换到 OpenAI：

```dotenv
OPENAI_API_KEY=your-key
OPENAI_MODEL=gpt-5-mini
OPENAI_TIMEOUT_SECONDS=60
OPENAI_MAX_RETRIES=2
OPENAI_MAX_CONCURRENCY=10
```

`OPENAI_FALLBACK_MODEL` is optional. `LLM_MODEL_ROUTES` accepts a JSON object such as `{"analysis":"gpt-5-mini"}`. Explicitly requested models are never silently replaced by the fallback model.

## Chat context configuration

```dotenv
CHAT_CONTEXT_MAX_TURNS=10
CHAT_CONTEXT_TOKEN_BUDGET=8000
CHAT_DEFAULT_MAX_OUTPUT_TOKENS=1024
CHAT_DEFAULT_SYSTEM_PROMPT=You are a helpful assistant.
```

Conversation history is stored in PostgreSQL. Context assembly selects the newest
complete turns that fit the input budget; provider-reported Usage remains the source
of truth for accounting. Long-term Agent Memory is intentionally not part of chat history.

## Function Calling

当前内建四个业务工具：

- `query_order_count`：查询指定日期订单量；当前数据源明确标记为 Mock
- `query_order_amount`：查询指定日期订单金额；当前数据源明确标记为 Mock
- `query_reconciliation_status`：查询指定日期对账状态和异常数量；当前数据源明确标记为 Mock
- `knowledge_search`：在当前用户拥有的知识库中检索业务规则，返回 `S1/S2...` 来源

```bash
curl -X POST http://localhost:8000/api/v1/chat/tool \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{"conversation_id":"替换为会话 ID","message":"请查询 2026-11-12 的订单数量、订单金额和对账状态，并总结结果。"}'
```

工具由后端 Registry 注册和执行。模型只能选择已公开的 Schema，不能提交任意 Python 或 SQL。每次执行都经过参数校验、白名单、用户权限、超时及总调用次数限制，并用 `call_id` 把结果关联回模型。Phase 10.6 还会记录单次真实耗时，对结果递归脱敏和限长；多工具只有显式声明资源隔离安全时才并发，非幂等写工具始终串行。

项目目前没有真实订单业务表，因此三个订单工具通过
`DeterministicMockOrderRepository` 返回可重复的演示数据。Tool Schema 描述和执行结果都会明确携带 Mock 声明，不能作为生产订单数据使用。`knowledge_search` 不是 Mock：它复用 Phase 9 的本地 Qwen Embedding、pgvector、Reranker 和 Context Builder，并且使用后端当前 `user_id` 校验知识库 owner。

## Structured Outputs

`/chat/structured` 与普通文本生成相互独立，固定返回：

```json
{
  "order_count": 80,
  "total_amount": 12000.5,
  "risk_level": "medium",
  "analysis": "订单风险分析说明"
}
```

调用示例：

```bash
curl -X POST http://localhost:8000/api/v1/chat/structured \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{
    "conversation_id":"替换为会话 ID",
    "message":"分析订单数量 80、总金额 12000.5 元，其中 15 笔重复支付重试"
  }'
```

Provider 使用 Responses API 的 `text.format` 严格 JSON Schema；返回后，服务再次通过 Pydantic strict 模式校验类型、枚举、必填字段和额外字段。拒绝、不完整响应、非法 JSON 和 Schema 不匹配都会返回稳定错误，不会伪装成成功结果。

## Agent API（Phase 10.11）

普通执行：

```bash
curl -X POST http://localhost:8000/api/v1/agents/run \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{
    "input":"分析 2026-11-12 的订单数量、金额和对账状态，并给出结论",
    "allowed_tools":["query_order_count","query_order_amount","query_reconciliation_status"],
    "enable_planning":false
  }'
```

SSE 实时执行：

```bash
curl -N -X POST http://localhost:8000/api/v1/agents/run/stream \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -H 'X-Request-ID: my-agent-request' \
  -d '{"input":"查询订单并分析异常"}'
```

响应 Header `X-Agent-Task-ID` 可用于后续查询和取消：

```bash
curl -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/agents/tasks/替换为任务ID

curl -H 'X-User-ID: dev-user' \
  'http://localhost:8000/api/v1/agents/tasks/替换为任务ID/events?after_sequence=0&limit=100'

curl -X POST -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/agents/tasks/替换为任务ID/cancel
```

`X-User-ID` 只是开发测试身份，生产环境会明确禁用。SSE 断开只停止订阅，不会自动取消底层任务。客户端提供的步数、工具次数和 timeout 只能收紧服务端上限。详细设计与边界见 [Phase 10.11 实施报告](docs/phase-10.11-report.md)。

## LangGraph Workflow（Phase 12）

Docker Compose 现在包含独立 `worker`。API 创建业务任务后，Worker 通过 PostgreSQL Claim/Lease 认领，Graph State 由官方 PostgreSQL Checkpointer 保存：

```bash
docker compose up --build -d
docker compose ps
docker compose logs -f worker
```

创建本地对账 Workflow：

```bash
curl -X POST http://localhost:8000/api/v1/workflows \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{"workflow_type":"reconciliation","input":{"sources":["mock"],"approval_threshold":0.7},"idempotency_key":"demo-001"}'
```

查询状态和 SSE：

```bash
curl -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/workflows/替换为任务ID
curl -N -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/workflows/替换为任务ID/events/stream
```

完整接口、审批调用和边界见 [Workflow API 使用说明](docs/workflow-api.md) 与 [Phase 12 最终报告](docs/phase-12.12-final-report.md)。

## Multi-Agent 协作（Phase 13）

Phase 13 在 Phase 12 Worker/Checkpoint 上增加了 Supervisor、结构化 Planner、Capability Registry、并行 Worker Agent、确定性聚合、冲突审查和 HITL。启动方式不变：

```bash
docker compose up --build -d
docker compose ps
docker compose logs -f worker
```

创建一个不依赖 Mock 订单数据的确定性对账任务：

```bash
curl -X POST http://localhost:8000/api/v1/multi-agent/tasks \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{
    "goal":"核对 ledger 与 payment 的记录，输出差异和证据",
    "input":{
      "records":[
        {"record_id":"R-1","amount":"100.00","system":"ledger"},
        {"record_id":"R-1","amount":"100","system":"payment"},
        {"record_id":"R-2","amount":"80","system":"ledger"},
        {"record_id":"R-2","amount":"75","system":"payment"}
      ]
    },
    "idempotency_key":"multi-agent-demo-001"
  }'
```

金额归一化、匹配和差异统计由 Python 确定性服务执行，不交给模型自由计算。创建响应中的 `data.task.id` 是 Collaboration ID：

```bash
curl -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/multi-agent/tasks/替换为任务ID
curl -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/multi-agent/tasks/替换为任务ID/subtasks
curl -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/multi-agent/tasks/替换为任务ID/executions
curl -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/multi-agent/tasks/替换为任务ID/result
curl -N -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/multi-agent/tasks/替换为任务ID/stream
```

详细请求、冲突审批、取消和恢复方式见 [Multi-Agent API 使用说明](docs/multi-agent-api.md) 与 [Phase 13 最终报告](docs/phase-13.4-13.12-final-report.md)。
