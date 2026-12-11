# Phase 13.1：Multi-Agent 现有项目分析

> 文档状态：现状审查基线  
> 审查日期：2026-11-27  
> 项目基线：Phase 1—Phase 12 已完成，最新业务迁移为 `0011_workflow_approval`  
> 阶段边界：本阶段只分析现有实现，不编写 Multi-Agent 业务代码、不新增数据库迁移、不修改 API

## 1. 审查结论

当前项目已经具备实现 Multi-Agent 的主要底座：统一 LLM Provider、Tool Calling、RAG、Memory、单 Agent Runtime、结构化 Planner，以及基于 LangGraph 的可恢复 Workflow Engine。Phase 13 不应该重新实现模型调用、工具循环或任务恢复，而应在这些能力之上增加“多智能体协作领域层”。

现有系统尚未包含真正的 Multi-Agent 协作语义。当前 `AgentTask` 只代表一次单 Agent 运行，`WorkflowTask` 只代表一次 LangGraph 业务工作流；二者都不能直接充当一次多 Agent 协作的业务根对象。Phase 13 至少还缺少 Agent Definition/Capability Registry、结构化委派任务、Agent 间消息协议、结果聚合与冲突处理、协作级预算和循环保护，以及独立的 Multi-Agent API。

因此，Phase 13 的正确演进方式是：

```text
Multi-Agent Collaboration（新增业务领域）
  -> LangGraph Workflow（编排、并行、暂停、恢复）
    -> Agent Runtime Adapter（调用既有单 Agent Runtime）
      -> LLM / Tool / RAG / Memory（复用既有能力）
```

## 2. 当前整体架构

```mermaid
flowchart TB
    Client[HTTP / SSE Client] --> API[FastAPI API]
    API --> Chat[Chat Service]
    API --> AgentAPI[Agent Service]
    API --> WorkflowAPI[Workflow Service]
    API --> RAG[RAG / Retrieval]
    API --> Memory[Memory Service]

    AgentAPI --> Runtime[AgentRuntime]
    Runtime --> Planner[Planner / PlanningExecutor]
    Runtime --> Tools[ToolRegistry / ToolExecutor]
    Runtime --> Router[ModelRouter]

    WorkflowAPI --> WorkflowDB[(Workflow Business Tables)]
    Worker[Workflow Worker] --> WorkflowDB
    Worker --> Engine[WorkflowEngine]
    Engine --> Registry[GraphRegistry / Compiler]
    Engine --> Checkpoint[(LangGraph PostgreSQL Checkpoint)]
    Engine --> Adapter[Workflow Service Adapters]
    Adapter --> Runtime
    Adapter --> RAG
    Adapter --> Memory
    Adapter --> Router

    Tools --> RAG
    RAG --> Vector[(PostgreSQL + pgvector)]
    Memory --> Vector
    Router --> Provider[OpenAI / Ollama Qwen]
```

项目现有依赖方向基本稳定：Controller 负责协议转换，Application Service 负责业务用例，Runtime/Workflow 负责执行控制，Repository/Provider 负责外部资源。Multi-Agent 应沿用这个方向，不让 Graph Node 直接操作 HTTP、数据库 Session 或 Provider Client。

## 3. 单 Agent Runtime 现状

### 3.1 核心组件

| 组件 | 位置 | 当前职责 | Phase 13 复用方式 |
| --- | --- | --- | --- |
| `AgentRuntime` | `app/agent/runtime/runtime.py` | 建立 State/Context、deadline，选择普通或 Planning Executor | 所有 Worker Agent 的唯一执行入口 |
| `AgentContext` | `app/agent/core/context.py` | 封装可信用户、会话、任务和运行上下文 | 由 Multi-Agent Adapter 为每个子任务独立创建 |
| `AgentConfig` | `app/agent/core/config.py` | 模型、工具、步骤、超时、Planning 等限制 | 由 Agent Definition 与协作预算共同收敛 |
| `AgentResult` | `app/agent/core/result.py` | 标准化终态、输出、引用、Usage | 转换为子任务结构化结果 |
| `AgentStateMachine` | `app/agent/core/state_machine.py` | 合法状态迁移与安全事件 | 继续作为单次 Agent 执行边界 |
| `AgentExecutor` | `app/agent/runtime/executor.py` | ReAct 模型/工具循环 | 不重复实现 |
| `PlanningAgentExecutor` | `app/agent/runtime/planning_executor.py` | 规划、依赖执行、Replan | 用于单个专家 Agent 内部规划，不等同于多 Agent Supervisor |
| `AgentTaskManager` | Agent Service 装配层 | 进程内后台任务、订阅与事件广播 | 不作为 Multi-Agent 生产调度器 |
| `AgentStatePersistenceService` | `app/agent/persistence/service.py` | 单 Agent 快照和事件持久化 | 保留单 Agent 审计，并由新增关联表连接协作子任务 |

### 3.2 当前调用链

```text
Agent API
  -> AgentService（所有权、Memory Hook、任务持久化）
    -> AgentRuntime.run(context, config, state_sink)
      -> AgentExecutor 或 PlanningAgentExecutor
        -> ModelRouter
        -> ToolExecutor
      -> AgentResult
```

`AgentRuntime` 已处理单 Agent 所需的模型/工具循环、最大步骤、超时、取消信号和状态机，因此 Multi-Agent Worker 不得再实现一套 LLM Loop。新增层只负责“把哪个结构化子任务交给哪个 Agent、何时并行、如何汇总”。

### 3.3 当前 Planning 能力

`app/agent/planning/` 已经提供：

- 严格的 Pydantic `PlanSchema` 和结构化模型输出。
- Step ID、依赖引用、条件与工具步骤校验。
- DAG 环检测和依赖完整性校验。
- 按依赖顺序执行与失败传播。
- 有上限的 Replan，避免无限重规划。

这些能力适用于“一个 Agent 如何完成自己的任务”。Phase 13 的全局 Planner 需要生成“跨 Agent 的 Delegation DAG”，可以复用校验思想和部分通用算法，但不能直接把既有 Plan Step 当作 Multi-Agent 子任务，因为后者还需要 assigned agent、capability、父子关系、幂等键、独立执行记录和协作级预算。

## 4. Tool、RAG、Memory 与 LLM 基础能力

### 4.1 Tool

当前 `ToolRegistry` 和 `ToolExecutor` 已承担：

- 工具注册与 Schema 暴露。
- 部署白名单、任务允许列表和动态权限策略的交集校验。
- Pydantic 参数校验、超时、错误转换和结果脱敏。
- 由后端注入可信 `user_id` 等上下文，模型不能伪造身份。

Phase 13 的 Agent Definition 只能进一步缩小 `allowed_tools`，不能绕过既有 Tool 权限链。Supervisor 也不能因为角色更高就天然获得所有工具。

### 4.2 RAG

现有 RAG 已包含文档解析、分块、512 维 Embedding、pgvector 检索、可选真实 Rerank、上下文构建和无状态问答。Multi-Agent 的研究型 Agent 可以调用现有 RAG Tool/Service，但检索结果仍然是不可信输入，必须保留引用和 Prompt 边界。

### 4.3 Memory

现有 Memory 支持候选提取、重要度/置信度、去重、检索、衰减、审计和用户设置。Phase 13 可让 Agent Runtime 继续通过 Memory Hook 使用用户长期记忆，但不得把 Memory、Conversation、Agent Local State 或 Workflow State 合并为同一个对象。

### 4.4 LLM

`ModelRouter` 统一路由 OpenAI 与 Ollama Qwen Provider，本地默认模型为 `qwen3:8b`。Phase 13 的 Supervisor、Planner、Reviewer 都必须通过现有 Router 调用模型，并使用 Pydantic Schema 验证结构化输出，不能由 Graph Node 直接实例化 Ollama/OpenAI Client。

## 5. Phase 12 Workflow 现状

### 5.1 已有组件

| 组件 | 当前职责 | Phase 13 复用方式 |
| --- | --- | --- |
| `GraphRegistry` | 注册不可变 Graph Definition | 注册 Multi-Agent 专用 Graph |
| `GraphCompiler` | 注入 Checkpointer、编译与缓存 Graph | 复用编译缓存，不按请求重建图 |
| `WorkflowEngine` | start/resume、生命周期和执行协调 | 承载 Supervisor/Planner/Parallel Graph |
| `WorkflowRuntimeContext` | 注入不可序列化依赖 | 注入 Registry、Adapter、Session Factory 等服务 |
| Workflow State/Reducer | 可恢复状态与并行合并 | 建立独立 Multi-Agent State 和确定性 Reducer |
| PostgreSQL Checkpointer | 保存 LangGraph channel/version/pending writes | 继续使用官方兼容 Checkpoint 表 |
| Worker Claim/Lease | 数据库领取、租约、崩溃接管 | 作为 Multi-Agent 生产执行调度底座 |
| Workflow Approval | HITL 决策与审计 | 复用审批系统，不另建重复审批框架 |
| Workflow Event/SSE | sequence、backlog、cursor、实时流 | 扩展安全的 Multi-Agent 事件类型 |

### 5.2 当前调用链

```text
POST Workflow API
  -> 创建 WorkflowTask 并提交数据库
  -> Worker 原子 Claim + Lease
  -> WorkflowEngine 加载 Graph Definition
  -> GraphCompiler 取得已编译 Graph
  -> 使用唯一 thread_id 调用/恢复
  -> Node 通过 WorkflowRuntimeContext 调用现有服务
  -> Checkpointer 保存图状态
  -> WorkflowEvent 持久化并供 SSE 查询
```

Phase 13 应继续坚持以下边界：

- `workflow_task.status` 是工作流业务状态事实来源；Checkpoint 不是业务完成证明。
- Graph 顶层使用一个稳定且唯一的 `thread_id`，不要用 `checkpoint_ns` 表达业务层级。
- State 只能保存可序列化数据；Session、Repository、Client、Lock、Queue 和密钥不得进入 Checkpoint。
- 并行节点各自创建 `AsyncSession`，禁止共享请求级 Session。
- API/SSE 断开不终止 Worker 中的持久化任务。

## 6. 现有数据模型

### 6.1 已有业务对象

| 对象 | 语义 | 是否可直接代表 Multi-Agent 对象 |
| --- | --- | --- |
| Conversation/Message | 用户与助手的对话历史 | 否；不是 Agent 协议消息 |
| `AgentTask` | 一次单 Agent Runtime 执行 | 否；只能作为某次子任务执行的明细 |
| Agent State/Event | 单 Agent 工作状态和事件 | 否；不是协作共享状态 |
| `WorkflowTask` | 一次 LangGraph 业务工作流 | 否；可关联 Collaboration，但语义不同 |
| Workflow Execution | 一次 start/resume/retry 尝试 | 否；不是 Agent Execution |
| Workflow Event | Workflow 对外安全事件 | 可复用事件通道，但需新增事件类型 |
| Workflow Approval | HITL 审批事实 | 可以复用 |
| LangGraph Checkpoint | 图恢复状态 | 可以复用基础设施，不可代替业务表 |

### 6.2 当前迁移基线

迁移 `0001`—`0009` 覆盖聊天、RAG、Agent 和 Memory；`0010_workflow_core` 引入 Workflow 核心业务表；`0011_workflow_approval` 引入审批能力。当前没有 Multi-Agent Definition、Collaboration、Delegation Task、Agent Message、Conflict 或 Collaboration Cost 相关表。

## 7. API、SSE 与可观测性现状

现有 Agent API 提供运行、后台流、任务、事件和取消；Workflow API 提供任务创建、查询、事件流、取消/恢复及审批相关能力。当前没有 `/api/v1/multi-agent` 路由。

可直接复用的可观测性基础包括：

- 请求级 `request_id` 与 JSON 日志。
- Agent/Workflow 的 task、execution、event 标识。
- Prometheus Metrics 注册框架。
- SSE sequence、backlog、cursor 和 heartbeat。
- LLM Usage、步骤、工具调用及耗时数据。

Phase 13 仍需补充贯穿链路的 `collaboration_id`、`delegation_task_id`、`agent_id`、`agent_version`、`agent_execution_id`、`parent_task_id`、`correlation_id`、budget/usage 和 conflict/review 字段。

## 8. 身份与安全边界

当前系统具备可信 `user_id` 的资源隔离：查询带所有权条件，跨用户访问与不存在通常统一返回 404。开发环境可使用 `X-User-ID`，生产环境没有可信认证时会拒绝服务。

当前没有 tenant 表、可信 tenant Claim 或完整 RBAC，因此 Phase 13 V1 只能承诺 user scope 隔离，不能在文档或实现中宣称企业租户隔离。Agent 的 role 只是协作职责，不是用户权限角色；Agent Definition 中的 permission policy 只能缩小用户已有权限，不能放大权限。

此外需要防止：

- Agent 通过消息 payload 伪造 user/collaboration/权限上下文。
- 一个 Agent 读取另一个 Agent 的私有 Local Context。
- Prompt Injection 诱导 Supervisor 选择越权工具。
- SSE/日志/Checkpoint 泄露密钥、隐藏推理、原始敏感文档或未经脱敏的工具结果。
- 重试造成外部副作用重复执行。

## 9. 可复用、需适配与必须新增

### 9.1 可直接复用

- LLM Provider、`ModelRouter` 与 Usage 统计。
- `AgentRuntime.run()`、Agent State Machine 和执行限制。
- `ToolRegistry`、`ToolExecutor` 与既有权限链。
- RAG、Memory、Conversation 等业务服务。
- Phase 10 Planner 的严格 Schema、DAG 校验思路和循环上限。
- Phase 12 Registry、Compiler、Engine、Checkpointer、Worker Claim/Lease、HITL、SSE。
- 请求上下文、JSON 日志、Metrics 和统一异常结构。

### 9.2 通过 Adapter 复用

- 把 Delegation Task 转换为独立 `AgentContext`/`AgentConfig`。
- 把 `AgentResult` 校验并转换为子任务 Output Schema。
- 把 Agent 执行 Usage 计入协作总预算。
- 把单 Agent Task 与 Multi-Agent Execution 建立关联。
- 把 Multi-Agent 公开事件写入现有 Workflow Event/SSE 通道。

### 9.3 必须新增

- Agent Definition/Capability Registry 与 availability。
- Collaboration 业务根对象及其配置快照。
- Delegation Task、依赖、父子关系和幂等语义。
- Agent-to-Agent Message Contract 与 Message Router。
- Collaboration Shared State、Agent Local Context 与安全 Reducer。
- Agent Selector、Delegation Service 和 Runtime Adapter。
- Collaboration 级 Execution Guard、Cost Manager、深度/轮数/循环检测。
- Aggregator、Conflict Resolver、Reviewer。
- Supervisor/Planner/Parallel 专用 LangGraph。
- Multi-Agent API、查询视图、SSE 事件和 Metrics。

### 9.4 明确禁止混用

```text
AgentTask              != MultiAgentDelegationTask
WorkflowTask           != MultiAgentCollaboration
WorkflowExecution      != AgentExecution
Conversation Message   != Agent Protocol Message
Workflow State         != Agent Local State
Memory                 != Conversation History
Checkpoint             != 业务任务事实
Agent role             != 用户 RBAC role
```

## 10. 主要风险与设计约束

1. **无限委派和循环讨论**：必须有最大执行数、深度、轮数、时长、LLM 调用数、Token/Cost 和指纹循环检测。
2. **并行状态覆盖**：并行 Worker 只能返回局部增量，由确定性 Reducer 合并；禁止就地修改共享 dict/list。
3. **Session 并发安全**：每个并行节点/Agent 执行使用独立 `AsyncSession`。
4. **恢复后的重复副作用**：子任务需要稳定 idempotency key；外部副作用在执行前后写持久化边界。
5. **动态注册漂移**：Registry 启动期注册、校验后冻结；任务保存 Definition/Agent 版本快照。
6. **LLM 结果不可信**：Planner、Selector、Reviewer 输出均用 Pydantic 严格校验，非法结果进入受控失败或有限重试。
7. **金额/对账幻觉**：确定性金额计算、容差、冲突分类和汇总规则由 Python 完成，LLM 只做解释和非确定性分析。
8. **取消语义不一致**：协作取消以数据库状态和 Worker 协作为准，不能只依赖进程内 Cancel Token。
9. **事件泄露**：事件只发布允许字段和摘要，不发布隐藏推理、密钥和原始敏感 Payload。

## 11. 现状分析结论

Phase 13 具备良好的增量实施基础，但必须新增独立的 Multi-Agent 领域模型。推荐以 Phase 12 Workflow 作为持久化编排底座，以 Phase 10 Agent Runtime 作为每个 Worker Agent 的执行底座，在二者之间增加 Registry、Delegation、Communication、Guard、Aggregation 和 Review 层。

下一份文档 `phase-13.2-multi-agent-design.md` 给出目标架构、数据模型、协议、状态、Graph、API、安全和分阶段实施方案。方案确认之前不进入编码。
