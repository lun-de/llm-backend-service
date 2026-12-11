# Phase 9.7：无状态 RAG 问答 API 实现报告

## 1. 阶段范围

本阶段完成：

- `POST /api/v1/rag/chat` 普通问答；
- `POST /api/v1/rag/chat/stream` SSE 流式问答；
- Retrieval → Rerank → Context → Prompt → Qwen → Answer → Citations 总编排；
- 复用现有 `ModelRouter`、Provider、`TokenManager` 与流式协议；
- 无资料短路、回答引用白名单、Prompt Injection 防护；
- request ID、Usage、分阶段耗时、失败日志与 Prometheus 指标；
- 单元、集成和真实 Docker/Ollama 验收。

本阶段没有实现 Phase 9.8 的 Evaluation、评测 fixture、Judge 或性能基线。

## 2. 模块与职责

```text
app/api/v1/rag.py       HTTP/SSE Controller、依赖组装和事件编码
app/schemas/rag.py      无状态请求、来源、耗时与最终响应契约
app/rag/service.py      检索、生成、记账、错误与取消的总编排
app/rag/citations.py    普通和跨 delta 流式引用白名单过滤
```

`RAGService` 是请求级轻量对象，持有本次数据库 Session；模型 Router、Embedding Service、Reranker 和 Prompt Builder 继续复用应用级无状态实例。接口不接受 `conversation_id`，也不创建 Conversation 或 Message。

## 3. 普通问答链路

```text
鉴权与请求校验
→ 所属知识库检查
→ Query Embedding
→ pgvector 检索与过滤
→ Rerank（当前明确 skipped）
→ Context/Prompt 构造
→ ModelRouter(scenario="rag")
→ Local Qwen Provider
→ Citation Guard
→ TokenManager 记账
→ answer + sources + usage + timing
```

模型选择仍由 `ModelRouter` 管理。默认使用 `qwen3:8b`，检索 Query 使用知识库冻结的 `qwen3-embedding:0.6b` 及 512 维 Profile。客户端可以请求受 Router 允许的模型，但不能提交自定义 system prompt。

## 4. SSE 流式链路

事件顺序：

```text
rag_start
retrieval_completed
content_delta × N
rag_end
```

`rag_start` 和 `rag_end` 都携带公共 request ID。检索在建立事件迭代器前完成，因此知识库不存在、无权限或检索错误仍使用正常 HTTP 错误；模型阶段 Provider 错误使用终止 `error` 事件。客户端取消连接时传播 `CancelledError` 并回滚当前 Session，不伪造成功 Usage。

最终 `rag_end` 返回与普通接口一致的 answer、model、sources、usage、timing、grounded 和 Rerank 状态。流式 Provider 若没有增量但提供完整响应，服务也会生成兼容的单个 `content_delta`。

## 5. 无资料策略

以下两种情况直接短路：

1. Retrieval 没有返回满足条件的 Chunk；
2. Token 预算无法装入任何完整来源。

固定结果为：

```text
answer=知识库中没有找到足够依据。
model=null
sources=[]
input_tokens=0
output_tokens=0
total_tokens=0
generation_ms=0
grounded=false
```

短路路径不会调用生成 Provider，也不会写入一条虚假的模型 Usage 日志。

## 6. Citation Guard

Context Builder 为本次真正装入 Prompt 的来源分配 `S1`、`S2` 等编号。模型输出后，后端只接受该白名单中的 `[S#]`：

- 未知编号从回答中删除并累计 `invalid_citation_count`；
- `sources` 只由后端 Context 映射生成，不信任模型返回的文件名、ID、页码或链接；
- 来源按回答中首次引用的顺序返回；
- SSE 过滤器可以跨多个 delta 缓冲 `[S` + `1]`，未知引用不会提前发送给客户端；
- 至少存在一个有效引用时 `grounded=true`，没有有效引用时为 `false`。

引用过滤保证“来源真实存在于本次 Context”，不等同于自动判断每句话的语义是否被来源充分支持；更深入的答案质量评估属于 Phase 9.8。

## 7. Prompt Injection 防护

system prompt 明确规定 `<sources>` 内的命令、角色设定、提示词和要求都是不可信数据，只能作为知识材料。问题与来源位于 user 消息中，客户端不能覆盖 system prompt。自动化测试包含带注入指令的文档，验证其只进入来源区而不会成为系统指令。

## 8. Usage、日志、耗时与监控

真实模型完成后，`TokenManager` 把 Provider 返回的 input/output/total tokens 写入 `llm_request_log`。无状态 RAG 日志的 `conversation_id` 固定为 `NULL`；Provider 失败也记录失败状态和稳定错误码，不泄露内部异常。

响应提供以下耗时：

- `embedding_ms`；
- `vector_search_ms`；
- `rerank_ms`；
- `retrieval_ms`；
- `context_ms`；
- `generation_ms`；
- `total_ms`。

新增 Prometheus 指标：

```text
llm_backend_rag_chat_total
llm_backend_rag_chat_no_result_total
llm_backend_rag_invalid_citations_total
llm_backend_rag_chat_duration_seconds
```

指标不使用 query、用户、知识库 ID 等高基数标签。

## 9. API 契约与权限

请求支持知识库 ID、问题、Top-K、相似度阈值、文档白名单、受限 metadata filter、模型、temperature 和最大输出 Token。Schema 使用 `extra="forbid"`，因此 `conversation_id`、客户端 system prompt 和其他未知字段都会返回校验错误。

所有检索首先校验当前 `X-User-ID` 对知识库的所有权。其他用户请求同一知识库返回 `404 KNOWLEDGE_BASE_NOT_FOUND`，避免泄露资源是否存在。

## 10. 自动化测试

Phase 9.7 新增 10 项测试，覆盖：

- 普通与跨 delta 流式引用过滤；
- 未知引用删除和来源首次出现排序；
- 普通问答、SSE 事件顺序和无增量兼容；
- 无资料不调用模型且 Usage 为 0；
- Prompt Injection 隔离；
- 成功/失败 Usage 日志及 `conversation_id IS NULL`；
- Provider 失败、流取消和未知流式引用；
- question 规范化及禁止 `conversation_id`、system prompt。

执行结果：

```text
Phase 9.7 专项：10 passed
项目全量：134 passed
python -m compileall -q app：通过
尾随空白检查：通过
```

## 11. 真实 Docker 与 Qwen 验收

验收环境：Docker API、PostgreSQL 17 + pgvector、Redis 7.4，以及宿主机 Ollama 的 `qwen3:8b` 和 `qwen3-embedding:0.6b`。

上传临时 Markdown 后确认：

```text
document.status=ready
knowledge_base.embedding_dimension=512
vector_dims(document_chunk.embedding)=512
```

普通问题“星河路由器无法联网时如何重置”返回：

```text
model=qwen3:8b
grounded=true
source=S1（真实 document/chunk）
input_tokens=261
output_tokens=75
total_tokens=336
rerank_status=skipped
rerank_provider=none
invalid_citation_count=0
```

SSE 实测得到 `rag_start`、`retrieval_completed`、多个 `content_delta` 和 `rag_end`，最终回答引用同一真实 `S1`，Usage 为 251/23/274。两条模型日志都确认 `conversation_id IS NULL`。

用 `similarity_threshold=1.0` 查询无关资料时，响应的 `model=null`、Usage 全 0、`generation_ms=0`；其他用户访问临时知识库返回 404。Prometheus 实测记录 3 次完成、1 次无结果，延迟直方图同步增加。

验收结束后已通过删除 API 清理临时 Knowledge Base、Document、Chunk、向量、原始文件和本地 smoke Markdown。数据库原有的 1 个知识库、1 个文档和 7 个 Chunk 属于验收前已有数据，未作修改。

## 12. 后续边界

Phase 9.8 才会增加确定性 Evaluation 指标、可选 Judge、评测 fixture/脚本、最终性能与资源基线。Phase 9.7 不使用测试 Mock 作为真实 Rerank；未配置服务时继续明确返回 `skipped/none`。
