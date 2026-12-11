# Phase 9.3：Chunk 切分交付报告

## 1. 结论

Phase 9.3 已将 Phase 9.2 的临时解析结果接入持久化链路。上传或重处理文档时，Parser 返回的 `DocumentContent` 会按 Knowledge Base 创建时冻结的 Chunk Profile 切分，全部成功后原子替换 `document_chunk`，并把文档状态更新为 `chunked`。

当前 Chunk 已进入 PostgreSQL，但仍然只是文本和来源元数据，不包含 Embedding。服务没有调用 Ollama `qwen3-embedding:0.6b`，PostgreSQL 也仍未启用 pgvector；这些严格属于 Phase 9.4。

## 2. 三种切分策略

### Fixed Size

- 按估算 Token 预算累积文本。
- 优先在句号、问号、感叹号、换行和空白处分割。
- 找不到合适语义边界时，才回退到安全字符边界。
- 不产生空 Chunk，单个 Chunk 不超过 `chunk_size`。

### Sliding Window

- 每个窗口最多 `chunk_size` 个估算 Token。
- 下一窗口保留上一窗口尾部最多 `chunk_overlap` Token。
- 强制 `0 <= chunk_overlap < chunk_size`，确保游标持续前进。
- 根据窗口覆盖范围汇总 block、页码和章节元数据。

### Paragraph

- 优先完整合并一个或多个自然段。
- 加入下一段超过预算时先提交当前 Chunk。
- 单段本身超长时回退 Fixed Size，并写入 `fallback=fixed_size` 元数据。

## 3. Token 估算

Chat 和 RAG 现在共用 `app/core/token_estimation.py` 的 `HeuristicTokenEstimator`。当前按 UTF-8 字节数进行保守估算，只用于切分和请求前预算，不冒充模型真实 Usage。未来接入模型 tokenizer 时可以替换该接口，不需要修改 Splitter。

## 4. 数据模型

新增 `document_chunk`：

| 字段 | 说明 |
|---|---|
| `id` | UUID，未来可直接作为 Citation ID |
| `document_id` | 所属文档 |
| `knowledge_base_id` | 冗余知识库 ID，便于后续过滤 |
| `chunk_index` | 从 0 开始连续编号 |
| `content` | 标准化后的 Chunk 正文 |
| `token_count` | 切分时估算 Token 数 |
| `metadata` | title、block、page、section、strategy 等来源信息 |
| `created_at` | 创建时间 |

约束：

- `UNIQUE(document_id, chunk_index)`。
- `(document_id, knowledge_base_id)` 复合外键，防止 Chunk 写入错误知识库。
- `chunk_index >= 0`、`token_count > 0`、正文非空。
- 删除 Document 或 Knowledge Base 时级联清理 Chunk。
- Phase 9.4 才增加 `vector(512)` Embedding 列和向量索引。

## 5. 状态与事务

当前成功链路：

```text
pending -> processing -> parse -> split -> replace chunks -> chunked
```

解析和切分先在数据库事务外完成。全部 Chunk 草稿成功生成后，在一个短事务中：

1. 删除该文档旧 Chunk。
2. 批量写入全部新 Chunk。
3. 更新 `chunk_count`。
4. 更新文档状态为 `chunked`。

任何数据库步骤失败都会整体回滚。`reprocess` 在解析或切分失败时不会提前删除旧 Chunk，因此上一版完整 Chunk 得以保留；文档状态会记录为 `failed`，避免后续误认为当前处理成功。

## 6. 配置和 API

创建 Knowledge Base 可传：

```json
{
  "name": "产品手册",
  "description": "内部资料",
  "chunk_strategy": "paragraph",
  "chunk_size": 500,
  "chunk_overlap": 50
}
```

Embedding Provider、模型和 512 维仍由服务端冻结，客户端不能伪造。

新增只读接口：

```text
GET /api/v1/documents/{document_id}/chunks
```

接口先通过 Document JOIN Knowledge Base 校验 owner，其他用户统一得到 404。响应按 `chunk_index` 排序，便于本地学习和 Phase 9.4 验证。

## 7. 代码结构

```text
app/core/token_estimation.py
app/models/document_chunk.py
app/repositories/document_chunk_repository.py
app/schemas/document_chunk.py
app/rag/chunking/
  base.py
  fixed.py
  sliding.py
  paragraph.py
  factory.py
  service.py
migrations/versions/0004_document_chunks.py
```

## 8. 测试与边界

测试覆盖：

- 三种策略的确定性、连续编号和 Token 上限。
- 句子边界优先、滑动重叠、段落合并和超长段落回退。
- 页码、章节、block 元数据传播。
- 空文档和非法 overlap 拒绝。
- 上传后 Chunk 持久化及查询 API。
- `reprocess` 原子替换且不产生重复 Chunk。
- 重处理失败保留上一版完整 Chunk。
- Document/Knowledge Base 删除时级联清理。
- 用户隔离。

Phase 9.3 明确未实现：Embedding Provider、Ollama Embedding 调用、pgvector、向量索引、Retrieval、Rerank、Context Builder 和 RAG Chat。

## 9. 验证结果

- 全量自动化测试：`97 passed`，原有测试均保留。
- `git diff --check` 通过。
- Alembic PostgreSQL 离线 SQL 生成成功。
- Docker 镜像构建成功，真实数据库已执行 `0003_rag_constraints -> 0004_document_chunks`。
- API、PostgreSQL、Redis 容器均为 healthy，ready 检查返回 200。
- 使用真实 Docker PostgreSQL 上传本项目 README Markdown：文档状态为 `chunked`，生成并查询到 35 个 Chunk，随后临时 Knowledge Base、Document、Chunk 和文件均已清理。
