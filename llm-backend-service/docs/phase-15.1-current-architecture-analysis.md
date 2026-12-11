# Phase 15.1：现有项目与评估能力分析

## 1. 分析边界

本分析以当前仓库代码为唯一事实来源。本轮只做现状分析和技术设计，不修改业务代码、
不创建数据库迁移、不改变现有 API。

当前主要运行模块：

- FastAPI：app/main.py、app/api/v1/
- LLM Provider：app/llm/
- Agent 与 Tool：app/agent/、app/tools/
- RAG：app/rag/
- Memory：app/memory/
- LangGraph Workflow：app/workflow/
- Multi-Agent：app/multi_agent/
- Security：app/security/
- PostgreSQL：app/models/、app/repositories/
- Worker：app/workflow/worker/
- 测试：tests/unit/、tests/integration/、tests/security/

## 2. 已有评估能力

### 2.1 RAG 确定性评估

当前唯一成体系的评估入口是 POST /api/v1/rag/evaluation：

- Controller：app/api/v1/rag.py 的 evaluate_rag
- Service：app/rag/evaluation/service.py 的 RAGEvaluationService
- 数据集：app/rag/evaluation/dataset.py 的 EvaluationDatasetLoader
- 指标：app/rag/evaluation/metrics.py
- Schema：app/schemas/evaluation.py

已实现：

- 从受控本地目录加载 JSON 数据集，也支持请求内小批量 Case。
- 防止数据集名称路径穿越，限制 Case 数量并校验 Case ID 唯一。
- 复用 RAGService.ask_with_trace 的真实检索结果，不重复检索。
- 确定性计算 Recall@K、Hit Rate@K、MRR。
- 校验引用有效性和引用来源准确性。
- 未配置真实 Judge 时明确返回 not_evaluated，不使用 Mock 冒充。

缺口：

- 同步逐条执行，会占用 API 请求生命周期。
- 数据集没有数据库、Tenant、权限、版本、Golden 审核和历史快照。
- 结果不持久化，没有 Run、进度、暂停、取消、重试和报告。
- 缺少 Precision@K、NDCG@K 和 Generation Evaluation。
- JudgeEvaluationView 只是占位契约。

### 2.2 Agent 可复用事实

- AgentTask 保存状态、最终答案、Tool 次数和累计 Token。
- AgentExecutionEvent 保存严格有序的执行事件。
- AgentEventType 覆盖启动、步骤、Tool 成功/失败和终态。
- AgentState 保存 Tool Result、Usage、最终答案和错误。
- ToolExecutionResult 保存成功状态、耗时和安全摘要。

可评估任务完成率、Tool 成功率、调用顺序、重复调用、步骤数、终态和 Token。当前没有
Expected Tool Call、参数比较器、Prompt/Agent 配置版本快照和统一 Evaluation Run 关联。

### 2.3 Workflow 可复用事实

- WorkflowTask 保存类型、版本、状态、输入、结果和 Tenant。
- WorkflowExecution 保存 attempt、trigger、Worker、起止时间和 Checkpoint ID。
- WorkflowNodeExecution 保存 Node、attempt、状态和时间。
- WorkflowEvent 保存严格递增事件。
- WorkflowApproval 保存 HITL 请求和决策。
- WorkflowWorker 已实现 PostgreSQL Claim/Lease、心跳、并发、恢复和失败落库。

可评估 Workflow/Node 成功率、耗时、Retry、HITL、Checkpoint 和部分执行路径。缺少统一
Node 观测契约、动态 Edge 原因、路径约束 DSL 和质量报告。

### 2.4 Multi-Agent 可复用事实

- Collaboration、Task、Dependency、Execution、Message、Conflict 均已持久化。
- MultiAgentPlanner 提供企业对账确定性计划骨架。
- AgentSelector 按 Capability、权限和可用性确定性选择。
- ResultAggregator 和 ResultReviewer 提供聚合、冲突识别和人工升级。
- DeterministicReconciliationService 可确定性验证对账结果。

可评估 Delegation、Handoff、DAG、消息、冲突、重复任务和对账业务结果。缺少 Single-Agent
对比实验、协作收益、冗余率、聚合完整性和成本收益指标。

### 2.5 性能、Token 与成本

已有 LLMResponse.usage、AgentTask Token、LLMRequestLog、RAG Timing、Tool 耗时和
MetricsRegistry。缺少 Usage 来源标记、版本化模型价格、成本指标、分位数报告和可复现的
性能事实库。MetricsRegistry 适合运行监控，不适合替代 Evaluation Result。

### 2.6 Security

SecurityContext、数据库权威 RBAC、多租户隔离、Tool Guard、安全审计和敏感信息处理均可
复用。Evaluation API 不能接受调用方提交的 tenant_id 或 user_id 作为授权事实，Judge 也
不能绕过权限、审批和数据分类。

## 3. 能力差距

| 能力 | 当前状态 | Phase 15 决策 |
|---|---|---|
| Dataset CRUD/Version/Golden | 无数据库实现 | 新增 |
| Evaluation Run 状态机 | 无 | 新增 |
| 异步批量评估 | RAG 仅同步逐条 | 独立 Evaluation Worker |
| Evaluator Registry | 无 | 新增轻量注册表 |
| 统一 Metric/Report | 无 | 新增 |
| LLM Judge | 仅占位 | 真实 Provider 集成 |
| RAG 完整评估 | 部分确定性指标 | 扩展并兼容旧 API |
| Agent/Workflow/Multi-Agent | 有运行事实，无评估器 | 复用事实新增评估器 |
| Cost | 有 Token，无价格和成本 | 新增 |
| Regression/Experiment/Gate | 无 | 新增 |
| Online/Feedback/Optimization | 无 | 新增人工受控闭环 |

## 4. Tracing 评估结论

结论：只能部分支持，不能称为完整 Tracing。

已有 request_id、Agent Task/Event/Tool Call ID、Workflow/Execution/Node ID、
Collaboration/Task/Message ID，以及 Security Audit 的可选 trace_id。

缺少全链路统一 trace_id、标准 span_id、parent span、统一 Span Timing 和 Trace Exporter。
第一版应复用现有领域事件做轨迹评估，并增加最小 ExecutionTraceContext 传播。不能把
request_id 伪装成 Trace，也不能制造没有真实调用语义的假 span_id。

## 5. 后台任务结论

WorkflowWorker 的 PostgreSQL Claim/Lease、心跳、恢复和有界并发模式可复用，但它只处理
WorkflowTask。AgentTaskManager 是单进程 asyncio 后台任务，不适合可靠批量评估。

因此不立即引入 Celery 或 Kafka，而是新增采用相同可靠性模式的 EvaluationWorker，并以
独立 Docker Service 运行。它使用独立并发、Judge 并发和数据库连接预算，避免挤占在线
Agent。

## 6. 测试体系整合

当前 pytest 异步测试体系可直接复用：

- Pydantic、状态机和纯指标使用 Unit Test。
- Repository、Worker、Adapter 使用 Integration Test。
- FastAPI 使用 ASGITransport。
- PostgreSQL/pgvector 使用 Docker Integration Test。
- 现有 RAG Fixture、对账 Workflow 和 Phase 14 攻击测试可作为 Golden 种子。

pytest 保证代码行为；Evaluation Engine 评估模型、Prompt、检索和配置质量。CI 应先运行
pytest，再运行 Golden Dataset Gate，任一 Failure 都必须阻断。

## 7. 复用、改造和新增

直接复用：

- ModelRouter 和 LLM Provider。
- RAGService.ask_with_trace、Retriever、Vector Store、Embedding、Reranker。
- Agent Runtime、Task/Event、Tool Result。
- Workflow Engine、Checkpoint 和 Worker 可靠性模式。
- Multi-Agent Orchestrator、Planner、Selector、Aggregator、Reviewer。
- DeterministicReconciliationService。
- Security Context、Authorization、Audit 和 Tenant 过滤。

最小改造：

- 传播 Evaluation Correlation 和真实 Trace Context。
- Provider Usage 增加 actual、estimated、unavailable 语义。
- 现有 RAG Evaluation 迁入统一 Evaluator，保留兼容入口。
- MetricsRegistry 只增加低基数线上质量指标。

新增：

- app/evaluation/ 领域模块。
- Evaluation 表、Repository、API 和 Worker。
- Dataset、Run、Evaluator、Metric、Report、Experiment、Feedback。
- Quality Gate CLI 和对账 Golden Dataset。

## 8. 结论

当前项目具备建设 Evaluation Platform 的运行事实基础，但现有能力仍是小型同步 RAG
评估和多模块事件，不是统一平台。Phase 15 必须增量集成：不重建 Runtime；用独立 Run
和 Worker 隔离在线流量；关键业务使用确定性代码；语义质量使用 Judge；所有结果绑定
Dataset Version、配置和实现版本；Golden、复核和生产优化始终保留人工控制。
