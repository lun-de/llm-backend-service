# Phase 12.10：Adapter 与综合对账 Workflow

## Adapter

`app/workflow/adapters/services.py` 对现有 ModelRouter、AgentRuntime、ToolExecutor、KnowledgeSearchService 和 MemoryRetriever 做薄适配，没有在 Node 内重写 LLM、Tool、RAG 或 Memory。

## 对账 Graph

流程为：数据源并行采集 → 清洗 → 质量检查 → 对账 → Agent 分析 → 可选 RAG/Memory → 风险评分 → 自动处理或人工审批 → 报告。

本地数据源明确使用 `MockReconciliationSource`，所有记录携带 `data_source=mock`。真实数据源只需实现 `ReconciliationSource.collect()`，不改变 Graph。

RAG 和 Memory 未配置到 Worker 时明确返回 `skipped`，不会以 Mock 冒充真实检索。Docker Worker 已真实调用 Ollama `qwen3:8b` 完成 Agent 分析。

