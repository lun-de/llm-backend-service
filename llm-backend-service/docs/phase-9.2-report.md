# Phase 9.2：文档解析与数据摄取交付报告

## 1. 本阶段结论

Phase 9.2 已完成 Knowledge Base 和 Document 的完整摄取链路：用户可以创建隔离的知识库，上传 PDF、Markdown 或 TXT，服务会在一个请求内安全落盘、计算 SHA-256、检测重复文件、解析并记录最终状态。解析失败的文档会保留安全错误摘要和原始文件，可以通过 `reprocess` 重试。

本阶段严格停在 `parsed`，没有实现 Chunk、Embedding、pgvector、Retrieval、Rerank 或 RAG Chat。`chunk_count` 固定为 0，只有后续处理完成后才能进入 `ready`。

## 2. 模块职责

| 模块 | 职责 |
|---|---|
| `app/models/knowledge_base.py` | 知识库所有权和冻结的 Embedding/Chunk Profile |
| `app/models/document.py` | 文件元数据、状态机、失败原因、处理次数 |
| `app/repositories/*_repository.py` | 带 owner 约束的数据访问，不提交事务 |
| `app/rag/storage.py` | 流式大小/hash 校验、安全文件名、原子落盘、删除补偿 |
| `app/rag/normalization.py` | Unicode NFC、换行、控制符和空行标准化 |
| `app/rag/parsers/` | 统一 Parser 接口与 PDF/Markdown/TXT 实现 |
| `app/rag/services/knowledge_base_service.py` | Knowledge Base CRUD、Profile 冻结、级联文件清理 |
| `app/rag/services/document_ingestion_service.py` | 上传、状态机、解析、失败持久化、重试和删除编排 |
| `app/api/v1/knowledge_base.py` | Knowledge Base HTTP 契约 |
| `app/api/v1/document.py` | multipart 上传与 Document HTTP 契约 |

## 3. 数据与状态

新增表：

- `knowledge_base`：`owner_id + name` 唯一，记录 `local_qwen / qwen3-embedding:0.6b / 512` 配置快照，以及后续 Chunk Profile。
- `document`：记录显示文件名、受信任类型、MIME、实际大小、SHA-256、内部 `storage_key`、状态和安全错误摘要；`knowledge_base_id + file_hash` 唯一。

状态机：

```text
pending -> processing -> parsed
                      -> failed -> processing（reprocess）
```

上传创建 `pending` 后提交，开始解析前写入 `processing` 并增加 `attempt_count`。成功写入 `parsed` 和 `processed_at`；失败回滚当前工作后，在独立事务写入 `failed/error_code/error_message`。错误响应携带 `document_id`，调用方可以查询或重试。

## 4. 文件安全

- 默认最大值 10 MiB，按真实流式读取字节数判断，不信任 `Content-Length`。
- 只允许 `.pdf`、`.md`、`.markdown`、`.txt`，并校验 MIME 与文件内容。
- 拒绝 `/`、`\\`、NUL、`.`、`..` 和超长显示文件名。
- PDF 必须以 `%PDF-` 开头；文本必须为 UTF-8/UTF-8-SIG，不接受 NUL 二进制内容。
- 原文件名只用于展示；存储路径由随机 UUID 生成，数据库不保存客户端路径。
- 临时文件和最终文件位于同一根目录，通过 `os.replace` 原子移动。
- 删除时先移动到 `.trash`，数据库提交成功后清理；数据库失败则恢复文件。
- API 不返回 `storage_key`，日志和错误响应不包含正文或绝对路径。

## 5. 解析行为

- TXT：标准化后按空行保留段落块。
- Markdown：保留标题文本，并把最近标题记录为 `section`。
- PDF：通过 `asyncio.to_thread()` 执行同步解析，保留真实 `page_number`；无文本的扫描版 PDF 返回 `DOCUMENT_TEXT_EMPTY`，本阶段不做 OCR。
- 所有格式统一输出 `DocumentContent(title, blocks)` 和 `DocumentBlock(text, page_number, section, block_index, metadata)`，供 Phase 9.3 消费。

## 6. API

```text
POST   /api/v1/knowledge-bases
GET    /api/v1/knowledge-bases
GET    /api/v1/knowledge-bases/{id}
DELETE /api/v1/knowledge-bases/{id}

POST   /api/v1/knowledge-bases/{id}/documents
GET    /api/v1/knowledge-bases/{id}/documents
GET    /api/v1/documents/{id}
DELETE /api/v1/documents/{id}
POST   /api/v1/documents/{id}/reprocess
```

所有查询都使用当前 `X-User-ID`（仅 development/test）过滤。资源不存在与属于其他用户统一返回 404，避免 ID 枚举。生产环境仍按原设计禁用开发身份 Header。

## 7. Docker 和配置

新增配置：

```dotenv
RAG_STORAGE_ROOT=data/documents
RAG_MAX_DOCUMENT_BYTES=10485760
RAG_EMBEDDING_PROVIDER=local_qwen
RAG_EMBEDDING_MODEL=qwen3-embedding:0.6b
RAG_EMBEDDING_DIMENSION=512
RAG_DEFAULT_CHUNK_STRATEGY=fixed_size
RAG_DEFAULT_CHUNK_SIZE=800
RAG_DEFAULT_CHUNK_OVERLAP=120
```

Compose 将 `document_data` 挂载到 `/app/data/documents`。Dockerfile 在切换到非 root `app` 用户前创建并授权该目录。启动入口继续自动执行 `alembic upgrade head`。

## 8. 验证结果

- 全量测试：`87 passed`，原 Phase 1—8 的 66 个测试全部保留并通过。
- Alembic：`upgrade head --sql` 成功生成 PostgreSQL DDL；`0002_rag_documents` 建表，`0003_rag_constraints` 固定 512 维和文档状态等数据约束。
- Compose：`docker compose config --quiet` 通过。
- Docker：`docker compose build api` 构建成功；本地 API 容器已重建并执行 Phase 9.2 迁移，容器和 `/api/v1/health/ready` 均为 healthy/200。
- 静态差异：`git diff --check` 通过。

新增测试覆盖文本标准化、三个 Parser、损坏/空文档、安全文件名、路径穿越、大小/MIME/内容校验、SHA-256、Profile、用户隔离、重复文件、失败状态、重新处理、文件清理、知识库级联删除和完整 API 流程。

## 9. 明确留给后续阶段

- Phase 9.3：三种 Chunk 策略、Chunk 表、`parsed -> chunked`。
- Phase 9.4：实测 Ollama `qwen3-embedding:0.6b` 的 512 维能力、Embedding、pgvector、`ready`。
- Phase 9.5 以后：检索、真实 Rerank、Context Builder、无状态 RAG 问答和评估。

未配置真实 Rerank 服务时仍必须明确跳过，不能用 Mock 冒充生产能力。
