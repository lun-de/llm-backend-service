# Phase 10.7：业务工具开发实施报告

## 1. 本阶段目标

为企业级数据分析/大数据对账 Agent 提供四个受控业务工具：

```text
query_order_count(date)
query_order_amount(date)
query_reconciliation_status(date)
knowledge_search(query, knowledge_base_id)
```

本阶段只实现业务工具与真实 Service/RAG 链路，不进入 Phase 10.8 Planning。

## 2. 当前数据源审查结论

当前项目没有订单、交易或对账业务表，也没有可调用的真实订单服务。原三个工具直接在 handler 内按日期计算数据，虽然结果可重复，但没有业务 Service/Repository 分层，也容易让模型把演示数据误认为生产数据。

根据 Phase 10 总任务书，本阶段引入名称和响应都明确标记的：

```text
DeterministicMockOrderRepository
```

它不访问数据库，只用于本地演示和测试。所有订单工具的：

- Function Schema 描述明确声明 Mock。
- 结果包含 `data_source="mock"`。
- 结果包含 `source_name="deterministic_mock_order_repository"`。
- 结果包含中文 `mock_notice`。

因此不会用 Mock 冒充真实生产订单能力。

## 3. 订单业务分层

调用链：

```text
模型 Function Call
 -> ToolExecutor
 -> order_tools 参数适配
 -> OrderAnalysisService
 -> OrderRepository Protocol
 -> DeterministicMockOrderRepository
```

Repository 使用查询日期生成确定性的订单数量、金额、对账状态和异常数量。同一日期在不同调用中返回相同结果，便于测试和 Agent 多步骤分析。

接入真实订单系统时，只需要实现 `OrderRepository` 协议并向 `OrderAnalysisService` 注入，不需要修改 Agent Runtime、Tool Executor 或模型 Schema。

## 4. 三个订单/对账工具

### query_order_count

返回：

```text
date
order_count
data_source/source_name/mock_notice
```

### query_order_amount

返回：

```text
date
total_amount（字符串，避免浮点金额误差）
currency=CNY
data_source/source_name/mock_notice
```

### query_reconciliation_status

返回：

```text
date
status
exception_count
data_source/source_name/mock_notice
```

三个工具是无状态只读 Mock 查询，已声明 `concurrency_safe=True`。

## 5. knowledge_search 真实检索链路

`knowledge_search` 不使用 Mock，调用 Phase 9 已实现的真实链路：

```text
KnowledgeSearchTool
 -> ProductionKnowledgeSearchGateway
 -> 每次调用独立 AsyncSession
 -> KnowledgeSearchService
 -> RetrievalService
 -> KnowledgeBaseRepository.get_for_owner
 -> Local Qwen Embedding
 -> PgVectorStore
 -> Reranker（未配置真实服务时明确 skipped）
 -> RAGContextBuilder
 -> context + sources
```

工具只做检索和 Context 构建，不额外调用一次 LLM 生成答案。Agent 后续模型轮次根据真实 Observation 继续分析，避免嵌套模型调用和重复生成。

## 6. 知识库权限

模型参数只有：

```text
query
knowledge_base_id
top_k（可选）
similarity_threshold（可选）
```

没有 `owner_id` 或 `user_id`。owner 始终来自后端创建的 `ToolExecutionContext.user_id`：

```text
模型提供 knowledge_base_id
AND 后端提供当前 user_id
 -> KnowledgeBaseRepository.get_for_owner(id, user_id)
```

无权访问和知识库不存在都由 Retrieval Service 返回相同 404，再由 Tool 统一转换成不泄露资源存在性的 `TOOL_PERMISSION_DENIED`。在 owner 检查通过前不会调用 Embedding。

## 7. 来源引用

`KnowledgeSearchService` 使用 Phase 9 `RAGContextBuilder` 为最终检索结果分配连续来源编号：

```text
S1, S2, S3 ...
```

工具结果同时返回：

- 带 `[S#]` 标记的 `context`。
- `sources`：document/chunk/file/section/page/分数/排名/摘录。
- `query_model`。
- Rerank 是否执行、状态和 Provider。
- retrieved/included/omitted 数量。

没有检索结果时明确返回空 `context` 和空 `sources`，不伪造业务规则。

## 8. Session 与并发安全

`knowledge_search` 每次调用通过 `SessionFactory()` 创建独立 `AsyncSession`。因此同一模型轮次并发执行多个独立知识搜索时，不会共享 SQLAlchemy Session。

Embedding Service、数据库 Engine 和 Reranker 是进程级/可复用资源，Session 是调用级资源，符合 Phase 10.6 的并发约束。

本地 Ollama 首次加载 Embedding 模型可能超过通用工具的 5 秒默认超时，因此生产 Gateway 将 `RAG_EMBEDDING_TIMEOUT_SECONDS` 作为 knowledge_search 的单工具受控超时；其他工具仍使用全局工具超时。

## 9. 配置变化

默认 `TOOL_ALLOWED_NAMES` 新增：

```text
knowledge_search
```

原三个工具名称和接口保持不变。

## 10. 测试覆盖

新增与回归测试覆盖：

- 订单工具确实通过业务 Service/Repository。
- 同一日期结果可重复。
- 所有订单结果明确声明 Mock。
- 对账结果包含异常数量。
- knowledge_search 继承后端当前用户。
- 模型伪造 owner 字段被 Pydantic `extra=forbid` 拒绝。
- 无权知识库不泄露是否存在。
- Retrieval/Context Builder 保留 S# 来源、文档元数据和分数。
- 无检索结果返回空来源。
- Tool Catalog 暴露四个白名单工具。
- Tool Executor、Agent Runtime、ReAct 和原 Chat Tool 回归。

最终验收结果（Python 3.12.12）：

- Phase 1—10.7 全量测试：`183 passed`。
- Phase 10.7 业务工具/RAG 专项回归：`55 passed`。
- Phase 10.7 新增业务模块定向覆盖率：`91%`。
- Python 编译检查：`.venv/bin/python -m compileall -q app scripts tests` 通过。

## 11. 代码变更清单

新增：

```text
app/repositories/mock_order_repository.py
app/services/order_analysis_service.py
app/rag/services/knowledge_search_service.py
app/tools/business/knowledge_tools.py
tests/unit/test_business_tools.py
docs/phase-10.7-report.md
```

修改：

```text
app/tools/business/order_tools.py
app/tools/business/__init__.py
app/core/config.py
.env.example
tests/integration/test_tool_api.py
README.md
```

没有新增数据库迁移、API 路由或外部依赖。

## 12. 技术取舍

1. 订单数据没有真实来源时明确使用 Mock Repository，而不是创建看似真实的数据库表或隐式随机数据。
2. Tool 只负责参数和执行上下文适配，业务规则放在 Service，数据获取放在 Repository。
3. knowledge_search 复用 Retrieval 和 Context Builder，不嵌套 RAG LLM 问答，保持 Agent Loop 是唯一决策者。
4. owner_id 永远来自后端上下文，不接受模型参数。
5. 检索来源由后端生成，不让模型自行编造引用。

## 13. 已知边界

- 三个订单/对账工具仍是明确标记的 Mock，不能用于生产业务决策。
- 接入真实订单服务后，需要实现 Repository，并补充真实服务认证、超时和错误映射。
- knowledge_search 依赖本地 Ollama Embedding、PostgreSQL/pgvector 和已摄取的知识库文档。
- 未配置真实 Rerank 服务时继续明确返回 `rerank_status="skipped"`，不会使用 Mock Reranker。
- Phase 10.8 之前 Agent 尚无结构化 Planner；当前仍由 ReAct Loop 动态选择这些工具。

## 14. 验收结论

- [x] 三个订单/对账工具通过业务 Service。
- [x] 缺少真实订单库时使用明确标记、可重复的 Mock Repository。
- [x] 对账工具返回状态和异常数量。
- [x] knowledge_search 复用真实 Phase 9 检索链路。
- [x] 知识库权限继承当前后端用户。
- [x] 模型不能通过参数伪造 owner。
- [x] 保留 RAG 来源引用和排名分数。
- [x] 每个知识检索调用使用独立数据库 Session。
- [x] 未新增任意 Python/SQL 执行入口。
- [x] 未进入 Phase 10.8。

下一步需要用户确认后才能进入 **Phase 10.8：Task Planning**。
