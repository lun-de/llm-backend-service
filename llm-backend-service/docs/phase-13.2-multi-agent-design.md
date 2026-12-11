# Phase 13.2：Multi-Agent 企业级协作系统技术方案

> 文档状态：架构评审稿，待用户确认  
> 设计日期：2026-11-27  
> 输入基线：`phase-13.1-current-architecture-analysis.md`  
> 阶段边界：本阶段只设计，不新增业务代码、数据库迁移或 API；确认后再从 Phase 13.3 开始实施

## 1. 设计目标与非目标

Phase 13 在现有系统中增加一套可注册、可委派、可并行、可恢复、可审计、受预算保护的 Multi-Agent 协作能力。一个 Collaboration 接收用户目标，由 Supervisor/Planner 形成结构化 Delegation DAG，选择具有所需 capability 的 Agent，通过既有 `AgentRuntime` 执行，再由 Aggregator/Reviewer 形成最终结果。

核心目标：

1. Agent 定义、实例配置、执行记录严格分离。
2. Supervisor 依赖 capability，不依赖具体 Python Agent 类。
3. 委派、消息、输入、输出全部采用结构化契约。
4. 支持串行、条件、并行、汇总、审查、HITL 和断点恢复。
5. 使用数据库事实、Checkpoint 和幂等键实现可恢复执行。
6. 具有执行数、深度、轮数、时长、LLM 调用和 Token/Cost 多重保护。
7. 继续遵守可信 `user_id`、Tool 权限、脱敏和审计边界。

V1 非目标：

- 不实现动态上传任意 Agent Python 代码。
- 不实现跨进程点对点聊天式自由通信总线。
- 不将 Agent role 当作 RBAC 权限。
- 不宣称 tenant 隔离；当前仅支持 user scope。
- 不允许 Agent 自由创建无限下级 Agent。
- 不重写已有 Agent Runtime、Workflow Engine、RAG 或 Memory。

## 2. 总体架构

```mermaid
flowchart TB
    Client[Client] --> API[Multi-Agent API]
    API --> Service[Collaboration Service]
    Service --> CDB[(Multi-Agent Business Tables)]
    Service --> Workflow[Workflow Task / Dispatcher]

    Worker[Phase 12 Workflow Worker] --> Graph[Multi-Agent LangGraph]
    Graph --> Supervisor[Supervisor]
    Supervisor --> Planner[Delegation Planner]
    Planner --> Guard[Execution Guard / Cost Manager]
    Guard --> Selector[Capability Selector]
    Selector --> Send[LangGraph Send: Parallel Workers]

    Send --> Adapter[Agent Runtime Adapter]
    Adapter --> Registry[Agent Definition Registry]
    Adapter --> Runtime[Existing AgentRuntime]
    Runtime --> LLM[ModelRouter]
    Runtime --> Tool[ToolRegistry / Executor]
    Runtime --> RAG[Existing RAG]
    Runtime --> Memory[Existing Memory]

    Send --> Reducer[Deterministic Reducer]
    Reducer --> Aggregator[Aggregator / Conflict Resolver]
    Aggregator --> Reviewer[Reviewer]
    Reviewer -->|pass| Final[Final Result]
    Reviewer -->|bounded revision| Supervisor
    Reviewer -->|human required| HITL[Existing Workflow Approval]

    Graph --> Checkpoint[(LangGraph PostgreSQL Checkpoint)]
    Graph --> Event[(Workflow Event / SSE)]
    Adapter --> CDB
```

Phase 12 的 Workflow Worker 负责可靠地运行整张图；Phase 13 的 Agent Worker 是图中的业务角色，不应与操作系统进程或 Workflow Worker 概念混淆。

## 3. 核心领域对象

### 3.1 Agent Definition

Agent Definition 是启动时注册的不可变能力说明，不是运行中的实例：

| 字段 | 含义 |
| --- | --- |
| `agent_id` | 稳定逻辑标识，例如 `reconciliation.researcher` |
| `version` | 定义版本，任务创建后固定 |
| `name` / `description` | 展示名称与用途 |
| `role` | 协作职责，不代表用户权限 |
| `capabilities` | 可被 Selector 查询的能力集合 |
| `input_schema_key` | 输入 Pydantic Schema 注册键 |
| `output_schema_key` | 输出 Pydantic Schema 注册键 |
| `prompt_key` / `prompt_version` | 使用的 Prompt 版本 |
| `model_policy` | 模型场景、允许模型或降级策略 |
| `allowed_tools` | Agent 最大工具集合，只能进一步被用户/任务权限缩小 |
| `permission_policy` | 动态授权策略键 |
| `max_execution_seconds` | 单次执行时限 |
| `max_steps` / `max_tool_calls` | 单 Agent Runtime 限制 |
| `enabled` | 是否允许新任务选择 |
| `metadata` | 不参与权限判断的安全元数据 |

定义建议首版采用代码注册，而不是允许运行时数据库编辑。每个 Collaboration 保存被选择定义的版本快照，保证升级后仍可审计和恢复。

### 3.2 Agent Registry

Registry 是进程级只读组件：

1. 应用启动阶段注册内建 Definition。
2. 校验 ID/Version 唯一、Schema 可解析、工具存在、Prompt 存在、Capability 非空。
3. 完成后 `freeze()`，运行期禁止覆盖。
4. 支持按 `capability + enabled + availability + policy` 查询候选。
5. API、Workflow Worker 使用同一套定义构建逻辑。

Availability 表示当前定义是否可执行，例如依赖模型、工具或外部服务不可用时返回 unavailable。Availability 不改变 Definition 本身，也不能由 LLM 声称。

### 3.3 Collaboration

Collaboration 是用户可见的多智能体业务根对象：

```text
collaboration_id
user_id
workflow_task_id
goal
status
input_payload
policy_snapshot
agent_definition_snapshots
budget / usage
result / error
row_version
created_at / started_at / finished_at
```

它与 `WorkflowTask` 一对一或一对多关联，但不复用同一张表：前者描述多 Agent 业务语义，后者描述 LangGraph 调度和恢复语义。

### 3.4 Delegation Task

Delegation Task 是 Supervisor 分配给 Agent 的结构化工作单元：

```text
task_id
collaboration_id
parent_task_id
capability
title / objective
input_payload
input_schema_key / output_schema_key
assigned_agent_id / assigned_agent_version
status / priority
depth / round_no
idempotency_key / input_hash
dependency_count
output_payload / error
created_at / started_at / finished_at
```

任务依赖使用独立关系表表达。创建时校验 DAG 无环、依赖属于同一 Collaboration、深度/数量未超预算。相同 Collaboration 下的 `idempotency_key` 唯一，恢复或重试不得重复创建同一逻辑任务。

### 3.5 Agent Execution

Agent Execution 表示 Delegation Task 的一次具体尝试：

```text
execution_id
task_id
attempt
agent_id / version
agent_task_id（可空，关联已有单 Agent Task）
status
model / prompt_version
started_at / finished_at / duration_ms
llm_calls / tool_calls / input_tokens / output_tokens / estimated_cost
result_summary / error_code / error_message
```

一个 Delegation Task 可以因可重试错误产生多次 Execution，但只能有一个被接受的最终输出。

### 3.6 Agent Message

Agent Message 是结构化协议和审计记录，不复用 Conversation Message：

```text
message_id
collaboration_id
delegation_task_id
source_agent_id
target_agent_id（或 supervisor / broadcast）
message_type
payload_schema_key
payload
correlation_id
causation_id
sequence
created_at
```

首版采用“数据库持久化 + Graph State 引用”的受控路由，不做自由聊天总线。消息只允许协议规定的类型，接收方只读取授权范围内的安全 payload。

## 4. 状态设计与上下文隔离

### 4.1 Collaboration Shared State

Checkpoint 中的共享 State 只保存恢复图所需的紧凑信息：

```python
class MultiAgentState(TypedDict):
    collaboration_id: str
    user_id: str
    goal: str
    status: str
    current_round: int
    plan_version: int
    ready_task_ids: list[str]
    completed_task_refs: Annotated[list[TaskResultRef], append_unique_by_task_id]
    conflict_refs: Annotated[list[ConflictRef], append_unique_by_id]
    review: ReviewState | None
    guard_snapshot: GuardSnapshot
    final_result_ref: str | None
    last_error: SafeError | None
```

State 保存结果引用和安全摘要，不保存大型原始文档、完整 Tool 输出、Session、Client、Repository、密钥和隐藏推理。

### 4.2 Agent Local Context

每个 Agent 执行独立构造 Local Context：

- 当前 Delegation Task 的结构化输入。
- 只读的目标与必要共享摘要。
- 明确授权的依赖任务输出。
- 该 Agent 的 Prompt、工具白名单和运行限制。
- 后端注入的 `user_id`、collaboration/task/execution ID。

Local Context 不直接写回共享 State。输出必须通过 Agent Output Schema 校验，落库后仅由 Reducer 合并安全引用。

### 4.3 Reducer 规则

- 并行分支返回增量，不原地修改共享容器。
- `task_id`、`message_id`、`conflict_id` 作为去重键。
- 同一个 task 的多次尝试只接受状态机判定的 winner。
- Usage 使用整数加法，但必须依靠 execution 唯一键避免重复计费。
- 冲突不能靠“最后写入获胜”覆盖，必须创建 Conflict 记录。
- Reducer 必须确定性、可重放、与消息到达顺序尽量无关。

## 5. 协作模式

### 5.1 Supervisor–Worker

```mermaid
stateDiagram-v2
    [*] --> Validate
    Validate --> Plan
    Plan --> Guard
    Guard --> SelectAgents
    SelectAgents --> Dispatch
    Dispatch --> Collect
    Collect --> Aggregate
    Aggregate --> Review
    Review --> Complete: pass
    Review --> Plan: bounded revision
    Review --> Approval: human_required
    Approval --> Review: resume
    Guard --> Failed: budget/loop violation
    Review --> Failed: unrecoverable
    Complete --> [*]
    Failed --> [*]
```

Supervisor 只做目标解释、计划控制和路由决策。它不直接获得所有工具，也不自由读取所有 Agent 私有上下文。

### 5.2 Planner–Executor DAG

Planner 输出严格 Schema：

```text
plan_version
tasks[]:
  task_key
  capability
  objective
  structured_input
  dependencies[]
  priority
  expected_output_schema
completion_criteria
```

服务端验证任务数量、Capability 存在、Schema、依赖、环、深度和预算，随后才持久化。LLM 生成计划不等于计划已获执行授权。

### 5.3 并行 Agent

满足依赖且互不冲突的任务由 LangGraph `Send` fan-out。每个分支：

1. 重新加载 Delegation Task。
2. 原子申请 Execution Attempt。
3. 创建独立 Session 和 Agent Context。
4. 调用 Agent Runtime Adapter。
5. 校验 Output Schema 并提交结果/Usage。
6. 返回最小 State delta。

fan-in 由 Reducer 收集结果引用，再进入 Aggregator。任何分支都不得共享 SQLAlchemy `AsyncSession`。

### 5.4 Aggregator、Conflict Resolver 与 Reviewer

三者职责分离：

- **Aggregator**：按照确定性规则读取已接受结果，拼装候选总结果。
- **Conflict Resolver**：检测字段、事实、金额、引用或结论冲突；确定性冲突由 Python 规则处理，不能处理时生成 Conflict/HITL。
- **Reviewer**：使用严格 Review Schema 检查完整性、一致性、引用、风险和 completion criteria，返回 `pass`、`revise` 或 `human_required`。

Reviewer 的 `revise` 只允许在有限轮数内生成增量修订任务，不允许清空历史后无限重来。

## 6. Execution Guard 与 Cost Manager

每次计划、委派、重试、Replan 和 Resume 前执行 Guard：

| 限制 | 建议 V1 默认值 | 说明 |
| --- | ---: | --- |
| 最大 Delegation Task 数 | 32 | 包含修订任务 |
| 最大并行度 | 4 | 同时执行 Agent 数 |
| 最大委派深度 | 3 | 防止递归委派 |
| 最大协作轮数 | 4 | Supervisor/Reviewer 循环 |
| 最大单任务尝试 | 2 | 只重试可重试错误 |
| 最大总时长 | 15 分钟 | 使用单调时钟和持久化时间共同判断 |
| 最大 LLM Calls | 64 | 所有 Agent、Planner、Reviewer 合计 |
| 最大总 Token | 可配置 | 输入+输出累计 |
| 最大估算 Cost | 可选 | Provider 有价格配置时启用 |

默认值最终应进入集中 Settings，并允许请求只能向下收紧，不能由客户端放宽超过部署上限。

循环检测使用稳定指纹，例如：

```text
sha256(
  normalized_goal
  + capability
  + canonical_structured_input
  + sorted_dependency_result_hashes
)
```

同一指纹重复达到阈值，或 Reviewer 连续给出等价修订建议时终止并返回 `COLLABORATION_LOOP_DETECTED`。不能把模型自然语言的微小变化视为新任务来绕过保护。

## 7. Agent 选择与可用性

Selector 的决策顺序：

1. Registry 查询 capability 精确匹配候选。
2. 过滤 disabled/unavailable 定义。
3. 过滤 Schema、模型和依赖不满足的候选。
4. 计算用户权限、任务工具白名单与 Agent allowed tools 的交集。
5. 应用确定性优先级、版本和负载策略。
6. 只有存在多个等价候选且确有需要时，才让 LLM 在有限列表中建议；服务端再次校验。

首版不需要动态 Agent 实例池。一次具体 Execution 即运行实例，生命周期为 `created -> running -> succeeded/failed/cancelled/timed_out`。

## 8. 持久化设计

正式实施阶段建议新增迁移 `0012_multi_agent_core`，但本阶段不创建迁移。

### 8.1 建议表

| 表 | 关键职责 |
| --- | --- |
| `multi_agent_collaboration` | 协作根任务、用户归属、预算/Usage、最终结果、Workflow 关联 |
| `multi_agent_task` | 结构化委派任务、父子关系、Agent 绑定、输入输出、幂等 |
| `multi_agent_task_dependency` | Delegation DAG 边 |
| `multi_agent_execution` | 每次 Agent 尝试、AgentTask 关联、Usage、错误与耗时 |
| `multi_agent_message` | 协议消息、correlation/causation 和审计 |
| `multi_agent_conflict` | 冲突候选、规则/人工解决结果和状态 |

Agent Definition V1 采用代码 Registry，不建立可编辑定义表。若后续需要管理后台，再引入版本化发布表，不能直接在线覆盖正在运行任务的定义。

Cost 可以先聚合在 Collaboration/Execution 表中，不必为 V1 单独创建 cost record 表；若后续需要账单级审计，再增加 append-only ledger。

### 8.2 关键约束与索引

- 所有业务表主键使用 UUID/ULID 风格稳定 ID。
- `multi_agent_collaboration(user_id, created_at)` 建查询索引。
- `multi_agent_task(collaboration_id, status, priority)` 建调度索引。
- `(collaboration_id, idempotency_key)` 唯一。
- dependency 的 `(task_id, depends_on_task_id)` 唯一且禁止自依赖。
- execution 的 `(task_id, attempt)` 唯一。
- message 的 `(collaboration_id, sequence)` 唯一。
- 状态更新使用合法状态机和 `row_version` 乐观锁。
- JSONB 中只存经 Schema 校验和脱敏的数据。

### 8.3 事实来源

```text
Collaboration/Task/Execution 表 -> Multi-Agent 业务事实
Workflow Task/Execution 表      -> Graph 调度事实
Workflow Event 表               -> 对外事件历史和 SSE backlog
LangGraph Checkpoint            -> Graph 恢复状态
AgentTask/Event                  -> 单 Agent 内部执行明细
```

这些事实必须通过 ID 显式关联，不能互相替代。

## 9. Checkpoint、恢复、取消与 HITL

- Collaboration 创建后同步创建关联 Workflow Task，提交成功才由 Worker Claim。
- Graph `thread_id` 使用稳定的 Workflow Task ID；所有 Resume 继续使用同一个 thread。
- Registry Definition 版本和 Agent Definition 快照保存在业务记录中，恢复时必须匹配。
- Resume 前从业务表重新核对任务状态、预算和已完成执行，不能只信任 Checkpoint。
- 已成功且幂等键相同的子任务不重复执行；失败任务只按错误分类和重试策略重试。
- 取消先持久化 `cancel_requested`，Worker 在节点边界/模型工具边界协作退出；最终状态由 Worker 确认。
- 高风险工具、无法自动解决的业务冲突、预算扩容和低置信度最终结果可以触发现有 Workflow Approval。
- 审批 payload 只包含安全摘要和必要引用，审批决定使用已有幂等与审计机制。

## 10. 通信契约

建议 V1 的消息类型：

| 类型 | 发送方 -> 接收方 | 用途 |
| --- | --- | --- |
| `task.assigned` | Supervisor -> Agent | 结构化任务分配 |
| `task.progress` | Agent -> Supervisor | 安全进度摘要，不含隐藏推理 |
| `task.result` | Agent -> Supervisor | 已校验输出引用 |
| `task.failed` | Agent -> Supervisor | 分类错误与可重试性 |
| `clarification.requested` | Agent -> Supervisor/Human | 缺少必要输入 |
| `evidence.shared` | Agent -> Agent | 明确授权的证据引用 |
| `conflict.detected` | Aggregator -> Reviewer | 冲突记录引用 |
| `review.decision` | Reviewer -> Supervisor | pass/revise/human_required |

Message Router 负责 Schema 校验、身份字段覆盖、目标合法性、序列号、持久化和安全事件发布。Agent 提供的 source/target/user 字段不能被直接信任。

## 11. API 设计

建议新增前缀 `/api/v1/multi-agent`：

| 方法与路径 | 用途 |
| --- | --- |
| `POST /tasks` | 创建 Collaboration，支持 `Idempotency-Key` |
| `GET /tasks/{id}` | 查询协作摘要、状态、预算和结果引用 |
| `GET /tasks/{id}/agents` | 查询参与的 Agent 定义版本与可用性快照 |
| `GET /tasks/{id}/subtasks` | 查询 Delegation DAG 和状态 |
| `GET /tasks/{id}/executions` | 查询 Agent 执行尝试与 Usage |
| `GET /tasks/{id}/messages` | 查询已脱敏的协议消息 |
| `GET /tasks/{id}/result` | 获取最终结构化结果 |
| `GET /tasks/{id}/stream` | SSE backlog + live + cursor |
| `POST /tasks/{id}/cancel` | 请求协作取消 |
| `POST /tasks/{id}/resume` | 从可恢复/暂停状态继续 |

审批继续复用现有 Workflow Approval API，不重复设计 Multi-Agent 审批端点。所有查询先按可信 `user_id` 获取 Collaboration，再访问子资源；不存在与越权统一采用现有资源隐藏策略。

创建请求示意：

```json
{
  "goal": "核对两份账单并输出差异和证据",
  "input": {
    "source_refs": ["document-id-a", "document-id-b"]
  },
  "policy": {
    "max_parallel_agents": 3,
    "max_rounds": 2,
    "max_total_tokens": 30000
  }
}
```

请求中的 policy 只能小于等于部署上限；Agent ID 默认不由客户端任意指定，而由服务端 capability selector 选择。

## 12. SSE 事件设计

在现有 `workflow_event` 通道增加安全事件类型：

```text
collaboration.created
collaboration.started
plan.created
plan.revised
task.created
task.assigned
task.started
task.completed
task.failed
agent.selected
aggregation.completed
conflict.detected
review.completed
approval.required
budget.warning
collaboration.completed
collaboration.failed
collaboration.cancelled
```

事件 payload 仅含公开 ID、状态、时间、进度、Usage 和安全摘要。禁止输出 Prompt、隐藏推理、密钥、完整工具参数/结果和原始敏感文档。断线重连继续使用现有 sequence/cursor/backlog，不保证“只投递一次”，客户端按 event ID/sequence 去重。

## 13. 可观测性

### 13.1 日志上下文

每条关键日志至少带：

```text
request_id
user_id（按现有脱敏策略）
workflow_task_id
collaboration_id
delegation_task_id
agent_id / agent_version
agent_execution_id
parent_task_id
correlation_id
round_no / attempt
```

### 13.2 Metrics

建议新增：

- `multi_agent_collaborations_total{status}`
- `multi_agent_collaboration_duration_seconds`
- `multi_agent_tasks_total{agent_id,status}`
- `multi_agent_task_duration_seconds{agent_id}`
- `multi_agent_active_agents`
- `multi_agent_llm_calls_total{agent_id,model}`
- `multi_agent_tokens_total{agent_id,direction}`
- `multi_agent_tool_calls_total{agent_id,tool,status}`
- `multi_agent_conflicts_total{type,resolution}`
- `multi_agent_guard_rejections_total{reason}`
- `multi_agent_review_revisions_total`

Label 不使用 user ID、task ID 等高基数字段。

## 14. 安全与权限模型

权限计算采用交集：

```text
实际可用工具
= 部署启用工具
∩ 当前可信用户权限
∩ Collaboration Policy
∩ Agent Definition.allowed_tools
∩ Delegation Task.allowed_tools
∩ Tool 动态权限策略结果
```

关键原则：

- Supervisor/Planner 输出是建议，不是授权。
- Agent role 不提升用户权限。
- 所有资源 ID 在服务端重新校验 user ownership。
- Agent 间 payload 使用显式 Schema 和大小限制。
- RAG/Tool/其他 Agent 的文本全部按不可信输入处理。
- 高风险外部副作用必须经过既有 Tool Policy、幂等门禁，必要时 HITL。
- Checkpoint、日志、事件和错误不保存密钥或隐藏推理。
- 当前只承诺 `user_id` 隔离；tenant/RBAC 留待独立身份工程实施。

## 15. 企业对账示例

首个 E2E 推荐使用确定性强、容易验证的对账场景：

```text
Supervisor
  -> Source A Research Agent ─┐
  -> Source B Research Agent ─┼-> Reconciliation Aggregator
  -> Policy Research Agent ───┘          |
                                      Conflict Resolver
                                           |
                                        Reviewer
                                           |
                                Final Report / HITL
```

Agent 负责读取资料、提取结构化事实和引用；Python 服务负责金额归一化、主键匹配、容差计算、差异分类和总计；Reviewer 检查证据覆盖和解释质量。这可以验证并行、Reducer、冲突、审批、恢复、预算与审计，而不会让 LLM 决定关键金额。

## 16. 建议目录结构

```text
app/multi_agent/
├── core/
│   ├── enums.py
│   ├── schemas.py
│   ├── state.py
│   ├── reducers.py
│   └── errors.py
├── registry/
│   ├── definition.py
│   ├── registry.py
│   └── bootstrap.py
├── delegation/
│   ├── planner.py
│   ├── selector.py
│   └── service.py
├── communication/
│   ├── contracts.py
│   └── router.py
├── execution/
│   ├── adapter.py
│   ├── guard.py
│   └── cost.py
├── aggregation/
│   ├── aggregator.py
│   ├── conflicts.py
│   └── reviewer.py
├── graphs/
│   ├── supervisor.py
│   └── reconciliation.py
└── persistence/
    └── service.py

app/models/multi_agent.py
app/repositories/multi_agent_repository.py
app/schemas/multi_agent.py
app/services/multi_agent_service.py
app/api/v1/multi_agents.py
```

Graph 文件只描述拓扑和薄节点；计划、选择、Guard、聚合、冲突等逻辑位于可独立测试的组件中。

## 17. 测试策略

1. **契约测试**：Agent Definition、Plan、Message、Task Input/Output、Review Schema。
2. **属性/边界测试**：DAG 环、深度、任务数、重复幂等键、循环指纹、预算临界值。
3. **单元测试**：Registry、Selector、Reducer、Guard、Aggregator、Conflict Resolver。
4. **集成测试**：Repository 状态机、并发 Claim、独立 Session、执行重试和 Usage 聚合。
5. **Graph 测试**：并行 fan-out/fan-in、Reviewer 修订、HITL、Resume、取消。
6. **安全测试**：跨用户访问、Tool 越权、身份伪造、Prompt Injection、事件脱敏。
7. **恢复测试**：Worker 在 Agent 完成前后崩溃、Checkpoint 恢复、幂等副作用。
8. **E2E**：企业对账输入 -> 并行提取 -> 确定性计算 -> 冲突/审查 -> 最终结果。
9. **回归测试**：现有 352 项测试必须保持通过，新增测试在此基础上增长。

真实 LLM/Rerank/Ollama 依赖通过显式集成测试验证；普通单元测试可以使用受控 Stub 验证协议，但不得用 Mock 冒充生产服务已可用。

## 18. 分阶段实施顺序

用户确认本方案后，建议严格按以下顺序实施：

### Phase 13.3：Agent Definition 与 Capability Registry

- 定义 Schema、Registry、启动注册、冻结、Capability 查询和 availability。
- 单元测试重复注册、未知工具、Schema/Prompt 校验和冻结行为。

### Phase 13.4：Collaboration、Task、Dependency 持久化

- 新增迁移、ORM、Repository、状态机、幂等键和 DAG 校验。
- 建立 Collaboration 与 WorkflowTask 的显式关联。

### Phase 13.5：Communication Contract 与 Message Router

- 实现协议消息、Schema 校验、correlation/causation、sequence、脱敏和审计。

### Phase 13.6：Context Isolation 与 Shared State

- 实现 Multi-Agent State、Local Context、Reducer、引用式结果和并行隔离测试。

### Phase 13.7：Delegation、Selector 与 Agent Runtime Adapter

- 将子任务安全转换为 AgentContext/Config。
- 复用 AgentRuntime，校验结构化输出并关联 AgentTask/Execution。

### Phase 13.8：Execution Guard 与 Cost Manager

- 实现任务数、并行度、深度、轮数、时长、LLM Calls、Token/Cost 和循环指纹保护。

### Phase 13.9：Aggregator、Conflict Resolver 与 Reviewer

- 确定性聚合、冲突记录、结构化 Review、有限修订与 HITL 路由。

### Phase 13.10：Supervisor、Planner 与 Parallel LangGraph

- 注册/编译 Multi-Agent Graph，实现 `Send`、Reducer、Checkpoint 和 Resume。

### Phase 13.11：Multi-Agent API、SSE 与可观测性

- 完成创建、查询、取消、恢复、结果和事件流 API。
- 增加日志上下文、Metrics、权限和脱敏测试。

### Phase 13.12：企业对账 E2E 与最终交付

- 落地对账场景、故障恢复、安全、Docker、全量回归和中文文档。
- 输出 Phase 13 最终报告、调用示例和本地验证手册。

## 19. 架构决策摘要

| 决策 | 结论 |
| --- | --- |
| Multi-Agent 是否重写 Agent Runtime | 否，通过 Adapter 复用 |
| 是否复用 `agent_task` 作为协作子任务 | 否，只作为单 Agent 执行明细关联 |
| 是否复用 `workflow_task` 作为 Collaboration | 否，显式关联但语义分离 |
| Agent Definition 首版是否数据库动态编辑 | 否，代码注册、启动冻结、保存版本快照 |
| Agent 通信是否使用 Conversation Message | 否，建立结构化协议消息 |
| 并行方式 | LangGraph `Send` + 确定性 Reducer |
| Checkpoint | 复用 Phase 12 PostgreSQL Checkpointer |
| HITL | 复用 Workflow Approval |
| 权限 | 所有策略取交集，只能收窄可信用户权限 |
| 多租户 | 当前不宣称支持，仅 user scope |
| 关键计算 | Python 确定性实现，LLM 负责提取、解释和建议 |

## 20. 待确认事项

进入 Phase 13.3 前，需要用户确认以下架构基线：

1. 接受新增独立 `multi_agent_*` 业务表，而不是复用 `agent_task`/`workflow_task`。
2. 接受 Agent Definition V1 使用代码 Registry、启动冻结，不提供在线编辑后台。
3. 接受权限继续以可信 `user_id` 为边界，Phase 13 不虚构 tenant/RBAC。
4. 接受首个 E2E 采用“企业对账”，金额和冲突核心规则由 Python 确定性实现。
5. 接受按 Phase 13.3—13.12 顺序逐步实施，每阶段完成代码、中文注释、测试和报告后再继续。

在这些事项确认前，本方案停留在设计评审状态，不开始代码实施。
