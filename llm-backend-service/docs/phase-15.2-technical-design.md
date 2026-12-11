# Phase 15.2：Agent Evaluation & Continuous Optimization 完整技术设计

## 1. 目标与边界

目标是建立 Offline Evaluation、Online Evaluation、Regression Testing 和 Continuous
Optimization 的统一闭环，使结果可追溯、可复现、可比较，并与在线 Agent 隔离。

非目标：

- 不重写 Agent、RAG、Workflow、Multi-Agent 或 Security。
- 不把 Judge 当绝对真值，不使用 Mock Judge 冒充真实能力。
- 不自动修改生产 Prompt、模型、权限策略或业务规则。
- 不绑定某个特定 CI 平台。

## 2. 总体架构

~~~mermaid
flowchart LR
    subgraph Control["Evaluation Control Plane"]
        API["Evaluation API"]
        Dataset["Dataset / Version / Golden"]
        Experiment["Experiment / Regression"]
        Gate["Quality Gate"]
        Feedback["Feedback / Review"]
    end

    subgraph Execution["Isolated Evaluation Execution"]
        Run["Run Coordinator"]
        Worker["Evaluation Worker<br/>PostgreSQL Claim / Lease"]
        Registry["Evaluator Registry"]
        Judge["LLM Judge"]
    end

    subgraph Existing["Existing Runtime Adapters"]
        Agent["Agent Runtime + Events"]
        RAG["RAG Service + Retrieval Trace"]
        Workflow["LangGraph Workflow + Checkpoint"]
        Multi["Multi-Agent Orchestrator"]
        Security["Security Context / Policy / Audit"]
    end

    subgraph Data["PostgreSQL"]
        EvalDB[("Evaluation Tables")]
        RuntimeDB[("Existing Runtime Tables")]
    end

    API --> Dataset
    API --> Run
    API --> Experiment
    Run --> EvalDB
    Worker -->|claim queued run| EvalDB
    Worker --> Registry
    Registry --> Agent
    Registry --> RAG
    Registry --> Workflow
    Registry --> Multi
    Registry --> Judge
    Existing --> RuntimeDB
    Registry --> EvalDB
    Security --> API
    Security --> Worker
    Experiment --> Gate
    Feedback --> Dataset
~~~

原则：

1. API 只创建 Run，大批量模型调用由 Worker 执行。
2. PostgreSQL 是 Run 状态和结果的唯一事实来源。
3. Evaluation Worker 独立部署、有界并发、可恢复。
4. Adapter 调用现有 Runtime，不复制业务实现。
5. Evaluator 失败隔离，缺少真实 Judge 时明确 not_evaluated。

## 3. 模块结构

计划新增：

~~~text
app/evaluation/
├── core/                  # Schema、Context、状态机
├── datasets/              # 版本、导入导出、Golden
├── evaluators/            # Registry 与各领域 Evaluator
├── execution/             # Coordinator、Adapter、聚合
├── experiments/           # Regression 与对比
├── gates/                 # Threshold Engine 与 CLI
├── online/                # Sampling、Feedback、Promotion
├── optimization/          # 仅生成建议
└── worker/                # PostgreSQL Claim/Lease Worker
~~~

Evaluator 使用 Protocol 或 ABC、显式注册表和 Pydantic 输入输出。自定义 Evaluator 只能由
服务端启动装配，不能通过 API 上传并执行 Python 代码。

## 4. Evaluation Core

核心对象：

- EvaluationDataset：数据集身份、类型、Owner、Golden 属性。
- EvaluationDatasetVersion：不可变版本和内容 Hash。
- EvaluationSample：属于固定版本的样本。
- EvaluationRun：可暂停、取消、恢复的后台评估任务。
- EvaluatorSpec：名称、版本、能力、超时和配置 Schema。
- EvaluationResult：Sample 在单个 Evaluator 下的结果。
- MetricValue：可聚合和比较的指标值。
- EvaluationReport：Run 汇总、失败、Gate 和配置快照。

Run 状态机：

~~~text
queued -> running -> completed
                  -> partially_failed
                  -> failed
queued/running -> pause_requested -> paused -> queued
queued/running/paused -> cancel_requested -> cancelled
~~~

规则：

- Pause/Cancel 是持久化请求，Worker 在 Sample 边界检查。
- 单个 Evaluator 失败写独立结果，其他 Evaluator 继续。
- 必需确定性 Evaluator 失败时 Run 不得为 completed。
- Worker 丢失 Lease 后不得继续提交结果。
- Result 唯一键保证重试幂等。
- Run、Sample 和 Judge 分别有并发限制。
- 每个 Evaluator 有独立 timeout，结果批量写入数据库。

## 5. Dataset 与 Golden Dataset

Sample 标准字段：

- sample_key
- input
- expected_output
- expected_tool_calls
- expected_retrieval
- expected_constraints
- evaluation_tags
- metadata

字段按 Dataset 类型选择使用，全部由 Pydantic 校验。

版本规则：

- Dataset 只保存身份和元数据。
- Version 状态为 draft、in_review、published、archived。
- Published Version 和 Sample 永久不可修改。
- 修改已发布数据时创建新的 Draft Version，采用 Copy-on-Write。
- Canonical JSON 生成 content_hash，Sample 生成 dedup_hash。
- Run 永远绑定明确的 dataset_version_id。
- 批量导入在单事务内校验、去重和写入。
- 导出包含 Schema Version 和 Hash，保证复现。

Golden 规则：

- Golden 只能来自 Published Version。
- 必须记录 reviewer、reviewed_at 和审核意见。
- LLM 生成的答案不能直接成为 Golden。
- 线上失败样本先成为 Candidate，人工审核后进入新版本。
- 历史 Golden Version 永不覆盖。

## 6. Evaluator 插件架构

统一接口概念：

~~~python
class BaseEvaluator(Protocol):
    spec: EvaluatorSpec

    async def evaluate(
        self,
        context: EvaluationContext,
        sample: EvaluationSampleSnapshot,
        execution: ExecutionSnapshot,
    ) -> EvaluatorOutcome: ...
~~~

EvaluatorOutcome 包含 status、metrics、passed、reason、evidence_refs、model_usage、
evaluator_version 和起止时间。

注册表启动时显式注册并冻结，name + version 唯一。Registry 校验配置和结果 Schema，
API 只能选择已注册 Evaluator。

Dataset Type 提供默认 Evaluator Profile。Evaluator 可声明依赖，Coordinator 拓扑排序，
同一层有界并发执行。

## 7. 指标职责划分

### 7.1 确定性代码

| 领域 | 指标 |
|---|---|
| RAG Retrieval | Precision@K、Recall@K、MRR、Hit Rate@K、NDCG@K |
| Citation | Validity、Source Accuracy、Context Coverage |
| Agent | Completion、终态、步骤、循环、Retry、Timeout |
| Tool | Selection、必要调用覆盖、参数、顺序、重复、执行成功率 |
| Workflow | Node、路径约束、State、Checkpoint、HITL、Retry |
| Multi-Agent | Delegation、选择、Handoff、冗余、并行效率、冲突 |
| Performance | P50/P95/P99、吞吐、Token、调用次数 |
| Reconciliation | 金额、数量、缺失、重复、字段类型、比例 |
| Security | 权限拒绝、Tenant 隔离、审批和敏感信息 |

### 7.2 LLM Judge

- Answer Correctness
- Answer Relevancy
- Faithfulness
- Instruction Following
- Response Completeness
- Reasoning Quality，仅评估公开摘要，不采集隐藏推理
- Report Quality
- Result Aggregation Quality

### 7.3 人工审核

- Golden 发布。
- 高风险和安全失败。
- Judge 低置信度或多个 Judge 冲突。
- 线上失败样本晋升。
- 生产优化建议批准。

最终通过规则：

~~~text
final_pass =
    all(required_deterministic_gates)
    AND judge_policy_satisfied_if_available
    AND no_required_human_review
~~~

必需指标缺失不能默认通过。failed、not_evaluated 和 review_required 必须严格区分。

## 8. LLM-as-a-Judge

输入包括用户问题、最终答案、可选 Reference、脱敏且限长的 Context、Rubric、评估维度和
公开执行摘要。

Pydantic 输出：

- score：0 到 1
- passed
- reason
- evidence
- dimension_scores
- confidence
- review_required

Judge 复用 ModelRouter 和真实 Provider。非法输出仅对传输或结构错误做有界重试；耗尽后
写 failed，不填默认分。

每次保存 Judge Model/Provider、Rubric Version、Prompt Version/Hash、Temperature、
Provider 支持时的 Seed、Token 上限、Usage 来源、输入 Hash、重试和耗时。

普通任务单 Judge；关键任务可重复 N 次并报告中位数和方差；高风险任务可多 Judge
交叉评估；分歧超阈值进入人工复核。预算耗尽时明确标记 not_evaluated_budget_exhausted。

## 9. RAG Evaluation

扩展现有 RAG 指标并纳入统一 Evaluator，旧 /api/v1/rag/evaluation 保留兼容适配。

Retrieval：

- Precision@K、Recall@K、MRR、Hit Rate@K、NDCG@K。
- Ground Truth 优先使用稳定 Chunk ID。
- 跨 Chunk 策略实验使用 Document ID、内容标记或业务相关性标签。

Generation：

- 确定性校验引用、来源、Reference 关键事实覆盖。
- Judge 评估 Faithfulness、Relevancy、Correctness、Context Utilization。
- Context Precision/Recall 基于实际送入模型的 Context Snapshot。

参数实验冻结 Top-K、Threshold、Chunk Size/Overlap、Embedding、Reranker、Filter、
Retrieval Strategy、Prompt 和 Model。Chunk 实验使用独立知识库版本或实验索引，不能覆盖
生产向量。

## 10. Agent、Tool 与 Trajectory

Task Evaluation 使用终态和 Expected Output 做确定性比较，语义回答使用 Judge。

expected_tool_calls 支持：

- required、optional、forbidden。
- Tool Name。
- exact、subset、schema、numeric tolerance、custom deterministic comparator。
- before/after 顺序。
- 最大调用次数和是否允许重试。

指标包括 Selection Accuracy、Argument Accuracy、Execution Success、Necessity
Precision/Recall、Duplicate Rate 和 Call Efficiency。敏感参数持久化前递归脱敏；必要时
只保存允许字段和 Hash。

Trajectory 第一版复用 Agent Event Sequence，检查连续重复 Tool、超额步骤、错误处理、
无终止、无效循环和不必要重试。Phase 15 增加最小 ExecutionTraceContext，把真实
trace_id/span_id 传播到 LLM、Tool、RAG 和事件；历史数据明确 trace_unavailable。

## 11. Workflow Evaluation

Sample 使用约束而不是固定唯一路径：

- required_nodes / forbidden_nodes
- allowed_paths
- transition_constraints
- state_assertions
- max_node_executions
- expected_interrupt / expected_resume
- checkpoint_required

Evaluator 读取现有 Task、Execution、NodeExecution、Event 和 Checkpoint 元数据，输出
Node、Transition、Path 和 Workflow 四级指标。动态 Workflow 只验证业务约束，不强制完全
相同路径。

## 12. Multi-Agent Evaluation

确定性指标：

- Delegation 覆盖和 DAG 合法性。
- Capability 与 Agent Selection 匹配。
- Handoff Success。
- 并行区间、Critical Path、重复执行和消息效率。
- Conflict 发现与解决。
- Aggregation 字段覆盖。
- Token、耗时和成本。

Task Decomposition、Aggregation 和 Report Quality 使用 Judge。

Single-Agent vs Multi-Agent 使用配对实验：固定 Dataset Version、Ground Truth 和尽量一致
的模型配置，比较成功率、质量、延迟、Token、成本和失败率，判断 Multi-Agent 是否有真实
收益。

## 13. Performance 与 Cost

统计 P50/P95/P99/平均耗时、Input/Output/Total Token、LLM/Tool/Retry/Timeout 次数、
Throughput、Success Rate、Cost Per Request/Task/Successful Task。

Usage 必须标记：

- actual：Provider 明确返回。
- estimated：本地估算。
- unavailable：无法可靠获得。

报告分别汇总，estimated 不得冒充 actual。

模型价格使用版本化 evaluation_model_price，保存 provider/model、输入输出单价、单位、
货币、生效时间和来源。Run 启动时冻结价格快照；未知价格的 Cost 为 unavailable，不是 0。

## 14. Regression、Experiment 与 Gate

Experiment Variant 冻结 Model、Prompt、Agent、RAG、Workflow、Multi-Agent 配置，
Dataset Version、Evaluator Profile、价格版本和可获得的 Git Commit。

只比较相同 Dataset Version 和兼容 Metric Version。报告绝对值、差值、百分比，以及样本量
允许时的置信区间；展示质量、成本和延迟 Trade-off。

Threshold 支持 Dataset、Metric、Tag、环境和严重级别：

- Warning 默认不阻断但必须可见。
- Failure 阻断。
- Security Critical 任何失败都阻断。
- Required Metric 缺失默认 Failure。

平台无关 CLI 设计：

~~~bash
python -m app.evaluation.gates.cli run \
  --dataset-version VERSION_ID \
  --profile release \
  --wait \
  --report evaluation-report.json
~~~

退出码：0 通过，1 门禁失败，2 评估执行错误或必需结果不可用。

当前仓库没有 CI/CD 配置，因此不新增特定平台文件，只交付 CLI、JSON 报告和接入示例。

## 15. Online Evaluation 与持续优化

采样策略：

- 所有请求采集低成本确定性指标。
- 普通请求按比例采样 Judge。
- 高风险、错误、差评和关键业务提高采样率。
- Sampling Decision 持久化。
- Judge 使用独立并发和预算，不阻塞在线响应。

Feedback 支持 Up/Down、Rating、Text 和 Category，关联 Tenant/User、Request/Trace、
Agent Task、Workflow、Collaboration、Model、Prompt 和配置版本。Feedback 是信号，不直接
等于正确率。

闭环：

~~~text
线上采样 -> 问题检测 -> Failure Candidate
-> 人工审核 -> Dataset Draft -> Golden Review/Publish
-> Offline Run -> Regression Compare -> Quality Gate
-> 人工批准发布 -> Online 验证
~~~

优化模块只生成问题聚类、失败原因和实验建议，没有生产配置写权限。

## 16. 数据库设计

计划在当前 0016_agent_memory_multi_tenant 后新增 Phase 15 迁移。最终拆分数量在编码前
按 Alembic 可审查性决定。

| 表 | 职责 |
|---|---|
| evaluation_dataset | Tenant、名称、类型、Owner、Golden |
| evaluation_dataset_version | 版本、状态、Schema、Hash、审核 |
| evaluation_sample | 固定 Version 的输入、期望、Tag、去重 Hash |
| evaluation_run | 状态、进度、配置快照、Claim/Lease |
| evaluation_result | Run/Sample/Evaluator 结果、通过、原因、证据 |
| evaluation_metric_value | Metric Version、数值或分类值、单位 |
| evaluation_report | 聚合、Gate 和 Comparison |
| evaluation_experiment | 实验身份、状态、Tag、备注 |
| evaluation_experiment_variant | Variant 配置快照和 Run |
| evaluation_feedback | 执行引用、评分、分类、文本 |
| evaluation_threshold | 指标、运算符、阈值、严重级别 |
| evaluation_model_price | Provider/Model、价格、货币、生效区间 |
| evaluation_review | Golden、Judge、Promotion 的人工审核 |
| evaluation_failure_candidate | 线上失败和晋升状态 |

共同规则：

- 所有租户数据包含 tenant_id。
- 索引覆盖 Tenant+Status+Created、Run+Sample、Dataset+Version 和执行引用。
- JSON 使用 JSONB，常用过滤字段使用普通列。
- Published Version 和已完成 Result 不可修改。
- Result 分页，大 Evidence 不进入列表。
- 被 Run 引用的 Published Version 不允许物理删除。
- 第一版由 Repository 强制 Tenant，PostgreSQL RLS 是后续纵深防御。

## 17. API 与权限

统一前缀 /api/v1/evaluations。

Dataset：

- POST/GET /datasets
- GET/PATCH/DELETE /datasets/{dataset_id}
- POST /datasets/{dataset_id}/versions
- POST /datasets/{dataset_id}/versions/{version_id}/samples
- POST /datasets/{dataset_id}/versions/{version_id}/import
- GET /datasets/{dataset_id}/versions/{version_id}/export
- POST /datasets/{dataset_id}/versions/{version_id}/submit-review
- POST /datasets/{dataset_id}/versions/{version_id}/publish
- GET /datasets/{dataset_id}/stats

Run：

- POST/GET /runs
- GET /runs/{run_id}
- POST /runs/{run_id}/pause、resume、cancel
- GET /runs/{run_id}/results
- GET /runs/{run_id}/report

Experiment：

- POST/GET /experiments
- GET /experiments/{experiment_id}
- POST /experiments/{experiment_id}/variants
- POST /experiments/{experiment_id}/run
- POST /experiments/compare

Feedback/Online：

- POST/GET /feedback
- POST /failure-candidates/{id}/promote
- GET /metrics
- GET /dashboard

建议权限：

- evaluation.dataset.read/write/review/publish
- evaluation.run.read/execute/cancel
- evaluation.experiment.read/write/execute
- evaluation.feedback.create/read
- evaluation.report.read
- evaluation.threshold.read/write
- evaluation.price.read/write

所有 ID 先按可信 Tenant 查询，防止 IDOR。API 不接受 tenant_id/user_id 作为授权事实。

## 18. 现有模块集成

| 模块 | 集成方式 |
|---|---|
| ModelRouter | 被测模型与 Judge 复用，配置和并发池分离 |
| RAGService | 复用 ask_with_trace，不重写检索 |
| AgentRuntime | Adapter 调用 Runtime，结果关联 AgentTask |
| ToolExecutor | 从真实 Tool Result/Event 构建 Snapshot |
| Workflow | 创建真实 Workflow Task，由现有 Worker 执行 |
| Multi-Agent | 调用现有 Orchestrator，关联 Collaboration |
| Security | API/Worker 重建可信 Context，Repository 强制 Tenant |
| Audit | 发布、取消、Gate、Review、Promotion 写审计 |
| MetricsRegistry | 只增加低基数总量、耗时和状态 |

旧 RAG Evaluation API 保留，不做破坏性删除。

## 19. 对账 Golden Dataset

第一版覆盖：

1. 正常对账。
2. 金额差异。
3. 数据缺失。
4. 字段异常、空值和重复。
5. 历史异常知识检索。
6. 复杂 Multi-Agent 对账。
7. Tool/Workflow 失败与恢复。
8. 权限、跨租户、审批和敏感信息。

金额、数量、比例、缺失、重复和权限全部由确定性 Evaluator 验证。报告表达、解释完整性和
引用忠实度可使用 Judge，但不能覆盖确定性失败。只使用合成和脱敏数据。

## 20. 测试方案

Unit：

- Dataset Version、Hash、去重和不可变性。
- Run 状态机、Registry、依赖排序、超时和失败隔离。
- 各领域 Metric。
- Judge 非法输出、重试、分歧和 unavailable。
- Threshold、Regression 和 Cost。

Integration：

- PostgreSQL Repository 和 Tenant 隔离。
- Worker Claim/Lease、暂停、取消、恢复和部分失败。
- Agent/RAG/Workflow/Multi-Agent Adapter。
- Trace 和运行实体关联。
- API、RBAC、IDOR 和审计。

Performance：

- 大批量分页与批量写。
- 三层并发限制。
- Judge Timeout。
- Worker 崩溃恢复。
- 评估高负载时在线 API 隔离。

最终运行 Phase 1-14 全量测试，以当前 402 tests 为不回退基线。

## 21. 开发顺序

用户确认后分阶段实施：

1. Phase 15.3：数据模型与 Dataset Management。
2. Phase 15.4：Evaluation Core、Registry 与 Worker。
3. Phase 15.5：确定性 Metric 与 RAG Evaluation。
4. Phase 15.6：真实 LLM Judge 与人工复核。
5. Phase 15.7：Agent、Tool、Trajectory 与 Trace 最小增强。
6. Phase 15.8：Workflow、Multi-Agent 和 Single vs Multi。
7. Phase 15.9：Performance、Usage 来源和 Cost。
8. Phase 15.10：Experiment、Regression 和 Quality Gate。
9. Phase 15.11：Online Evaluation、Feedback 和 Optimization。
10. Phase 15.12：对账 Golden Dataset 与综合验收。

~~~mermaid
flowchart LR
    D["15.3 Dataset / DB"] --> C["15.4 Core / Worker"]
    C --> R["15.5 RAG"]
    C --> J["15.6 Judge"]
    C --> A["15.7 Agent / Tool"]
    A --> W["15.8 Workflow / Multi-Agent"]
    R --> P["15.9 Performance / Cost"]
    J --> P
    W --> P
    P --> E["15.10 Experiment / Gate"]
    E --> O["15.11 Online / Optimization"]
    O --> F["15.12 Golden / Final"]
~~~

## 22. 风险控制

- Judge 不稳定：确定性 Gate 优先、重复评估、方差和人工复核。
- 挤占在线资源：独立 Worker、连接池、并发和预算。
- 历史不可复现：不可变 Version 和完整配置快照。
- 敏感数据进入 Judge：权限、脱敏、长度上限、审计、可禁用外部 Judge。
- 动态 Workflow 误判：约束式评估，不比较唯一固定路径。
- 估算成本误导：明确 actual、estimated、unavailable。
- 自动优化越权：只产出建议，没有生产写权限。
- Tracing 被高估：复用事件并传播真实上下文，不制造假 Span。

## 23. 本轮停止点

Phase 15.1 和 Phase 15.2 到此完成。本轮不创建 app/evaluation，不修改数据库，不创建
Alembic 迁移。必须等待用户明确确认后，才能从 Phase 15.3 开始编码。
