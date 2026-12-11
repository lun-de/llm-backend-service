# Phase 9.4：Embedding 与 pgvector 交付报告

## 1. 结论

Phase 9.4 已把文档摄取链路扩展为 `parse -> split -> embed -> atomic replace -> ready`。默认通过 Ollama OpenAI-compatible Embeddings API 调用 `qwen3-embedding:0.6b`，请求模型原生返回 512 维向量，校验通过后写入 PostgreSQL `vector(512)`。

本阶段只负责向量生成和存储，不包含 Retrieval、Rerank、Context Builder 或 RAG Chat。没有配置真实 Rerank 服务时不会创建 Mock Rerank。

## 2. 代码结构与职责

```text
app/embedding/
  base.py                 Provider 抽象接口
  types.py                稳定 EmbeddingResponse
  exceptions.py           稳定异常与可重试标记
  local_qwen_provider.py  Ollama/Qwen 协议、超时、重试、并发和响应校验
  service.py              跨批次编排和最终完整性校验
  factory.py              Provider 与 Service 装配
```

`DocumentIngestionService` 仍负责请求内同步编排。Provider 不接触数据库，Repository 不调用模型，职责保持分离。

## 3. 512 维保证

- 请求明确传递 `dimensions=512`。
- 每批返回数量必须与输入数量一致。
- 每条向量长度必须严格等于 512。
- 拒绝 NaN 和正负 Infinity。
- 应用不截断、不补零、不伪造维度。
- Chunk API 不把内部向量返回给客户端。

## 4. 批处理与可靠性

`EmbeddingService` 按 `RAG_EMBEDDING_BATCH_SIZE` 顺序分批，合并后再次检查总数量、维度和有限数值。Provider 通过独立的超时、最大重试次数和并发信号量保护 Ollama。

只有连接失败、超时、限流和上游 5xx 等临时错误允许有限重试。非法输入、错误维度或非法数值不会重试。

## 5. 数据库与迁移

迁移 `0005_pgvector_embeddings`：

1. `CREATE EXTENSION IF NOT EXISTS vector`。
2. 为 `document_chunk` 增加 `embedding vector(512)`。
3. 增加 cosine HNSW 索引，`m=16`、`ef_construction=64`。
4. 文档状态增加 `ready`。

Compose PostgreSQL 镜像切换为 `pgvector/pgvector:pg17`，继续挂载原 `postgres_data` 命名卷，不删除数据库。

为避免升级时丢失 Phase 9.3 数据，旧 Chunk 原样保留且 `embedding` 暂时允许为空。新上传或重处理成功的文档保证所有 Chunk 都有 512 维向量，并以 `ready` 作为完整性边界。后续 Retrieval 只能查询 `ready` 文档。

## 6. 原子性

模型调用在数据库写事务外完成。所有向量通过校验后，短事务才执行：

1. 删除该文档上一版 Chunk。
2. 写入完整的新 Chunk 与向量。
3. 更新 `chunk_count` 和 `processed_at`。
4. 把状态更新为 `ready`。

任何一步失败都会回滚。解析、切分或 Embedding 失败时，旧 Chunk 和旧向量继续保留，文档状态记录为 `failed`，可再次调用 reprocess。

## 7. 配置

```dotenv
RAG_EMBEDDING_PROVIDER=local_qwen
RAG_EMBEDDING_BASE_URL=http://127.0.0.1:11434/v1
RAG_EMBEDDING_API_KEY=ollama
RAG_EMBEDDING_MODEL=qwen3-embedding:0.6b
RAG_EMBEDDING_DIMENSION=512
RAG_EMBEDDING_TIMEOUT_SECONDS=120
RAG_EMBEDDING_MAX_RETRIES=2
RAG_EMBEDDING_MAX_CONCURRENCY=2
RAG_EMBEDDING_BATCH_SIZE=32
```

Docker 中 `RAG_EMBEDDING_BASE_URL` 使用 `http://host.docker.internal:11434/v1`。

## 8. 测试

自动化测试覆盖：

- Provider 单条、批量、空输入和超批次。
- 请求确实携带 `dimensions=512`。
- 临时失败重试。
- 返回数量不匹配、维度错误、NaN 和 Infinity 拒绝。
- Service 分批和顺序保持。
- 上传成功进入 `ready`。
- Chunk 数与向量数一致。
- Embedding 失败保留上一版完整向量。
- SQLite 测试使用 JSON type variant，生产仍使用 pgvector。
- Alembic 离线 SQL 包含 extension、`VECTOR(512)` 和 HNSW 索引。

## 9. 实机验收结果

- 全量自动化测试：`106 passed`。
- Alembic 离线 SQL 生成成功。
- Docker API、PostgreSQL、Redis 均为 healthy。
- 数据库迁移版本：`0005_pgvector_embeddings`。
- pgvector 扩展版本：`0.8.7`。
- PostgreSQL 列类型：`vector(512)`，cosine HNSW 索引存在。
- 已下载真实模型 `qwen3-embedding:0.6b`。
- Ollama `/v1/embeddings` 批量输入返回 2 条向量，实际维度均为 512。
- Ollama `/api/embed` 批量输入返回 2 条向量，实际维度均为 512。
- 使用 Docker API 上传 README，文档进入 `ready`，生成 7 个 Chunk；数据库确认 7 个向量全部非空，`vector_dims` 最小值和最大值均为 512。
- 临时验收 Knowledge Base、Document、Chunk 和原始文件已删除。
