# Phase 14.7：RAG Security

## 交付内容

- Knowledge Base、Document 和 Document Chunk 增加可信 `tenant_id`。
- Document 增加 classification、trust level、security status、source 和扫描元数据。
- pgvector SQL 在数据库召回阶段同时过滤 tenant、knowledge base、ready 状态和 safe 状态。
- 客户端不能提交 tenant Filter；Tenant 只从 Security Context 注入。
- 文档入库切块后执行 Prompt Injection 扫描，恶意文档不生成向量并进入 failed 状态。
- 检索结果在进入 Reranker/Context 前再次扫描，高风险 Chunk 不会发送给 LLM。
- 新增跨租户 KB 隐藏和 SQL Tenant Filter 集成测试。
