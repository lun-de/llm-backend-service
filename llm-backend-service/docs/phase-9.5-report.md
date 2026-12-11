# Phase 9.5：Retrieval 检索引擎实现报告

## 1. 阶段范围

本阶段实现独立的 Retrieval 检索引擎，范围严格限定为：

```text
用户问题
→ Query Embedding
→ PostgreSQL pgvector Vector Search
→ 候选 Top-N
→ Similarity Threshold
→ 最终 Top-K
→ Retrieval Results
```

已支持知识库、文档和白名单元数据过滤，返回 Chunk 内容、相似度、文件来源与阶段耗时。Phase 9.6 的真实 Rerank、Context Builder，以及 Phase 9.7 的 RAG Answer、引用和 SSE 均未提前实现。

## 2. 模块职责

```text
app/api/v1/retrieval.py
  HTTP Controller；解析当前用户、组装依赖并映射请求/响应。

app/schemas/retrieval.py
  API 契约；规范 query、Top-K、阈值、document_ids 和元数据白名单。

app/rag/retrieval/service.py
  检索编排；权限与 Profile 校验、Query Embedding、召回、阈值、Top-K、耗时和指标。

app/rag/retrieval/types.py
  与 HTTP/数据库实现解耦的内部 Retrieval 结果类型。

app/rag/vector_store/base.py
  BaseVectorStore 抽象、稳定过滤条件与数据库候选结果契约。

app/rag/vector_store/pgvector.py
  PostgreSQL 实现；构建原生 cosine SQL，并在数据库内完成过滤、排序和 LIMIT。
```

Controller 每次请求创建轻量 Service 和 Vector Store 对象，但共享应用生命周期内的配置、EmbeddingService、Provider、连接池与指标 Registry；数据库 Session 仍保持每请求隔离。

## 3. PostgreSQL 原生 cosine 检索

距离表达式使用 pgvector SQLAlchemy 扩展：

```python
DocumentChunk.embedding.cosine_distance(query_vector)
```

生成的 PostgreSQL 运算符是 `<=>`。SQL 以 distance 升序排序，并在数据库内执行 `LIMIT`；应用只接收有限候选行，再换算：

```text
similarity = 1 - cosine_distance
```

查询同时约束：

- `document_chunk.knowledge_base_id` 等于目标知识库；
- `document.status = ready`；
- `document_chunk.embedding IS NOT NULL`；
- 可选文档 ID、文件类型和 JSONB 元数据条件。

因此没有全量读取向量到 Python 后计算的内存与性能问题。现有 `vector_cosine_ops` HNSW 索引与查询距离函数一致；小数据集或高过滤选择性场景下 PostgreSQL 仍可能选择顺序扫描，这是优化器的正常成本选择。

## 4. Top-K、阈值与候选集

默认值：

| 配置 | 默认值 | 作用 |
|---|---:|---|
| `RAG_RETRIEVAL_DEFAULT_TOP_K` | 5 | API 未指定时的最终数量 |
| `RAG_RETRIEVAL_MAX_TOP_K` | 50 | 部署级最终数量上限 |
| `RAG_RETRIEVAL_OVERSAMPLE_FACTOR` | 3 | 阈值过滤前的候选放大倍数 |
| `RAG_RETRIEVAL_DEFAULT_SIMILARITY_THRESHOLD` | 0.25 | 默认最低 cosine similarity |

数据库候选数量为 `top_k × oversample_factor`，并受部署上限约束。Service 对候选应用阈值后再截取最终 Top-K。这样为后续 Rerank 预留候选空间，但本阶段不会执行 Rerank。

## 5. 过滤与输入安全

支持以下过滤条件：

- 知识库 ID：强制条件；
- 文档 ID 列表：请求中自动去重；
- `file_type`：只允许 `pdf`、`markdown`、`txt`；
- `page_number`：匹配 Chunk 元数据中的 `page_numbers`；
- `section`：匹配 Chunk 元数据中的 `sections`。

请求和 `metadata_filter` 均使用 `extra="forbid"`。客户端不能传入任意 SQL、操作符、JSONPath 或未知字段；查询始终由 SQLAlchemy 参数化构建。

## 6. 权限与 Embedding Profile

检索先按 `knowledge_base_id + owner_id` 查询知识库。不存在或属于其他用户都返回相同的 `404 KNOWLEDGE_BASE_NOT_FOUND`，避免泄露资源是否存在；权限失败发生在 Query Embedding 之前，不会产生无意义的模型调用。

知识库保存创建时的 Embedding Profile。检索前同时校验 Provider、模型和维度是否与当前部署一致。仅维度相同并不代表向量空间兼容，因此任何一项不一致都返回 `409 EMBEDDING_PROFILE_MISMATCH`，而不是静默计算错误相似度。

## 7. 响应与可观测性

每条结果返回：

- Chunk、Document、Knowledge Base ID；
- 文件名、文件类型、Chunk 顺序；
- Chunk 内容、Token 估算和来源元数据；
- `retrieval_score`。

响应还返回 Query Embedding 模型、Embedding 耗时、向量 SQL 耗时、检索总耗时、实际过滤条件，以及固定的 `rerank_applied=false`。空结果是正常业务结果，返回 `200` 与 `results=[]`。

新增 Prometheus 指标：

```text
llm_backend_rag_retrieval_total
llm_backend_rag_retrieval_empty_total
llm_backend_rag_retrieval_duration_seconds
```

指标标签不包含 query、正文、向量、用户 ID 或知识库 ID，避免高基数与敏感信息泄露。

## 8. 自动化测试

Phase 9.5 测试覆盖：

- Query Embedding 输入与 512 维向量透传；
- threshold、最终 Top-K 和 oversample 候选数量；
- 空结果与检索指标；
- 用户隔离，且权限失败前不调用 Embedding；
- 完整 Embedding Profile 不兼容时拒绝检索；
- PostgreSQL SQL 使用 `<=>`，并包含 ready、文档和 JSONB 条件；
- API 请求归一化、document ID 去重、过滤映射与响应契约；
- 请求省略 Top-K 或阈值时读取部署级默认配置；
- 任意元数据字段被 Pydantic 拒绝。

阶段新增测试执行结果：

```text
8 passed
```

项目全量测试执行结果：

```text
112 passed
```

## 9. 真实 Docker 验收

使用 Docker API、PostgreSQL pgvector、宿主机 Ollama `qwen3-embedding:0.6b` 创建临时知识库并同步上传两个 Markdown 文档：设备重置说明和咖啡制作说明。

真实查询“如何重置设备？”结果：

| 顺序 | 文档 | cosine similarity |
|---:|---|---:|
| 1 | 设备重置说明 | 0.7897 |
| 2 | 咖啡制作说明 | 0.3166 |

同时验证：

- `top_k=2` 返回两个按相似度降序排列的结果；
- 指定咖啡文档 ID 时只返回该文档；
- `file_type=markdown` 正常过滤；
- `section=设备重置` 只返回包含该章节的 Chunk；
- `similarity_threshold=1.0` 返回 `200` 和空数组；
- 其他 `X-User-ID` 检索同一知识库返回 404；
- 响应显示 `query_model=qwen3-embedding:0.6b`、`rerank_applied=false`；
- `/metrics` 可读取 Retrieval 总数、空结果数和耗时直方图。

临时知识库在验收结束后删除，不保留 smoke 数据。

## 10. 明确未实现

以下功能留待后续阶段：

- Phase 9.6：`BaseReranker`、真实 Rerank Provider、Context Builder、Token Budget 和去重；
- Phase 9.7：无状态 RAG 普通问答、SSE、Prompt Builder、来源引用和 Token Usage；
- Phase 9.8：标准数据集、Recall@K、MRR、引用正确率和最终性能验收；
- 关键词检索与 Hybrid Search。

本阶段没有使用 Mock Reranker 冒充真实能力，也没有把检索接口包装成已经能够回答问题的 RAG Chat。
