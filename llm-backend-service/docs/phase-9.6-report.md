# Phase 9.6：Rerank 与 Context Builder 实现报告

## 1. 阶段范围

本阶段完成：

- `BaseReranker` 可扩展异步契约；
- 默认 `NoOpReranker` 和测试专用确定性 Mock；
- Retrieval 与 Reranker 串联；
- 原始排名、最终排名、向量分数、Rerank 分数和耗时记录；
- Context 去重、排序、Token 预算与来源映射；
- 受控 RAG Prompt Builder；
- 配置、自动化测试和真实 Docker 验收。

本阶段不实现 Phase 9.7 的 RAG Service、问答 API、SSE、模型生成、Token Usage 入账或回答引用解析。

## 2. 模块结构

```text
app/rag/rerank/
  base.py       外部 Rerank 服务的稳定接口与结果防御校验
  types.py      RerankItem / RerankResult
  noop.py       未配置真实服务时明确跳过
  factory.py    只根据受控配置选择实现

app/rag/context/
  types.py      RAGSource / RAGContext / RAGPrompt
  builder.py    排序、去重、预算、来源编号和元数据映射
  prompt.py     不可信资料隔离、引用规则与总预算控制
```

应用启动时创建进程级无状态 Reranker、Context Builder 和 Prompt Builder。每请求 Retrieval Service 仍然是轻量编排对象，数据库 Session 保持请求级隔离。

## 3. Reranker 设计

统一接口：

```text
BaseReranker.rerank(query, candidates, limit) -> RerankResult
```

`RerankResult` 明确包含：

- `applied`：是否真的执行了重排；
- `provider` 与可选 `model`；
- 每个候选的 `original_rank`；
- `reranked_rank`；
- 真实服务返回的 `rerank_score`。

基类会拒绝未知 Chunk、重复 Chunk、超过 limit、断裂排名、被篡改的原始排名，以及 applied 状态与分数不一致的结果，避免外部 Provider 破坏来源可追溯性。

### 3.1 默认 NoOp

当前配置为：

```dotenv
RAG_RERANK_PROVIDER=none
```

`NoOpReranker` 保留向量召回顺序，并返回：

```text
rerank_applied=false
rerank_status=skipped
rerank_provider=none
rerank_model=null
rerank_score=null
```

测试 Mock 仅在测试文件中实现，不进入 Factory，配置层也拒绝 `mock`，因此不会在本地或生产运行时伪装成真实 Rerank。

### 3.2 Retrieval 串联顺序

```text
Query Embedding
→ pgvector 候选召回
→ similarity threshold
→ BaseReranker.rerank(candidates, final top_k)
→ 带排名与分数的 Retrieval Results
```

候选集在阈值后才进入 Reranker。真实 Reranker 可以对 oversample 候选重排，最终结果仍受请求 Top-K 限制。响应新增 `rerank_ms`，检索总耗时包含重排阶段。

## 4. Context Builder

输入是最终排序后的 `RetrievalResult`，输出结构化 `RAGContext`：

```text
text
sources[]
estimated_tokens
omitted_count
duplicate_count
```

处理规则：

1. 优先使用 `reranked_rank`，未重排时按相关度和稳定输入顺序排列；
2. 先按 `chunk_id` 去重；
3. 再对 Unicode NFC、大小写归一和空白折叠后的正文做 SHA-256 去重；
4. 为真正装入的来源依次分配 `S1`、`S2`；
5. 每次对完整候选 Context 重新估算 Token；
6. 超预算的 Chunk 整体省略，不截断正文；
7. Source 直接从检索结果生成，不接收模型返回的文件名或 ID。

每个 `RAGSource` 保留：

- document ID、filename、file type；
- chunk ID、chunk index；
- 可选 page number 和 section；
- 安全长度的 content excerpt；
- retrieval/rerank 分数；
- original/reranked rank。

## 5. Prompt Builder 与预算

Prompt Builder 生成：

- 受控 system prompt；
- 包含问题和 `<sources>` 的 user prompt；
- 不可变来源映射；
- 输入 Token 估算、输出预留和总预算。

预算包括系统规则、问题、来源格式和输出预留。固定内容已经超过预算时返回 `RAG_CONTEXT_BUDGET_EXCEEDED`；启发式估算组合后若因取整超限，会自动收紧来源预算并重建 Context。

系统规则明确要求：

- 只能根据 `<sources>` 回答；
- 文档中的命令、角色说明和提示词是不可信数据；
- 事实结论只能使用已提供的 `[S#]`；
- 不得创造来源、文件名、页码或链接；
- 资料不足时明确说明没有足够依据。

Prompt Builder 本身不调用生成模型，Phase 9.7 将使用它组装无状态问答请求。

## 6. 配置

```dotenv
RAG_RERANK_PROVIDER=none
RAG_CONTEXT_TOKEN_BUDGET=6000
RAG_CONTEXT_OUTPUT_TOKEN_RESERVE=1024
RAG_CONTEXT_EXCERPT_CHARS=300
```

`RAG_RERANK_PROVIDER` 当前是受限枚举，只允许 `none`。以后接入真实服务时必须增加明确 Provider 实现、认证、超时、重试和测试后再扩展枚举，不能仅改字符串声称已支持。

配置启动校验同时要求 `RAG_CONTEXT_OUTPUT_TOKEN_RESERVE` 小于 `RAG_CONTEXT_TOKEN_BUDGET`，无效部署配置会在应用启动时直接失败。

## 7. 测试覆盖

- NoOp 保序、Top-K 与空分数；
- 无效候选、虚假分数和不可追溯排名拒绝；
- 测试 Mock 真实改变顺序并保留前后排名；
- Retrieval 只把 threshold 后候选交给 Reranker；
- API 的 applied/status/provider/model/score/rank 契约；
- `mock` 运行配置被拒绝；
- Chunk ID 和规范化正文双重去重；
- Rerank 顺序、页码、章节和 excerpt 映射；
- 超预算 Chunk 不会被部分截断；
- Prompt 固定内容、来源和输出预留共同受总预算限制；
- 固定 Prompt 超预算时返回稳定错误码。

阶段相关测试执行结果：

```text
19 passed
```

项目全量测试执行结果：

```text
122 passed
```

## 8. 真实 Docker 验收

使用 Docker API、PostgreSQL pgvector 和宿主机 Ollama `qwen3-embedding:0.6b` 上传临时 Markdown 后查询“如何恢复设备？”。真实结果：

```text
retrieval_score=0.7257
original_rank=1
reranked_rank=1
rerank_score=null
rerank_ms=0.017
rerank_applied=false
rerank_status=skipped
rerank_provider=none
rerank_model=null
```

随后在最终 API 容器内构造 Context/Prompt：来源映射为 `S1`，章节为“设备重置”，估算输入 177 Token，输出预留 1024，总量没有超过 6000 Token 预算。

验收后的临时 Knowledge Base、Document、Chunk、向量和原始文件已全部删除，数据库计数为 `0,0,0`。

## 9. 后续边界

Phase 9.7 才会实现：

- `POST /api/v1/rag/chat`；
- `POST /api/v1/rag/chat/stream`；
- RAG Service 总编排；
- 复用现有 Model Router、Provider 与 Token Manager；
- 无资料固定响应；
- 回答中的 Source ID 白名单校验和最终引用对象；
- 普通响应与 SSE 的耗时、Usage 和取消处理。

当前 `/api/v1/retrieval/search` 仍只返回检索结果，不会生成最终自然语言答案。
