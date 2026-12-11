# Phase 13.4—13.12：Multi-Agent 最终实施报告

> 完成日期：2026-11-27  
> 基线：Phase 13.3 Agent Registry  
> 最终迁移：`0012_multi_agent_core`

## 1. 最终结论

Phase 13 剩余阶段已经落地为现有服务上的独立 Multi-Agent 领域，而不是另一套 LLM Loop。系统使用 Phase 12 Workflow Worker、PostgreSQL Checkpointer、HITL 和 SSE 承载可靠编排，每个 Worker Agent 通过 Phase 10 `AgentRuntime` 或明确的确定性业务服务执行。

实现链路：

```text
Multi-Agent API
 -> Collaboration + Workflow Task
 -> Workflow Worker Claim/Lease
 -> Supervisor LangGraph
 -> Structured Planner
 -> Capability Selector
 -> Send Parallel Workers
 -> AgentRuntime / Deterministic Reconciliation
 -> Result Aggregator + Conflict Records
 -> Reviewer
 -> Final Result / Existing HITL Approval
```

## 2. 分阶段交付

### Phase 13.4：持久化

新增 `multi_agent_collaboration`、`multi_agent_task`、`multi_agent_task_dependency`、`multi_agent_execution`、`multi_agent_message` 和 `multi_agent_conflict`。结构化列保存状态、父子关系、Usage、耗时、错误和关联 ID；JSON 只保存经过 Schema 校验的输入、输出和安全 Payload。

### Phase 13.5：通信

实现 Pydantic `AgentMessageContract` 和 Message Router，包含 message/task/source/target/type/payload/correlation/causation/sequence。Payload 使用 Agent Schema Registry 二次校验；协议消息不复用 Conversation Message。

### Phase 13.6：State 与 Context Isolation

实现 LangGraph `MultiAgentState`、幂等 Reducer、`AgentLocalContext` 和 Context Builder。Worker 只获得目标、结构化输入、显式依赖结果和工具白名单，不共享完整聊天历史、其他 Agent 私有状态或数据库 Session。

### Phase 13.7：Delegation 与 Runtime Adapter

实现结构化 `DelegationPlan`、DAG 环检测、Capability Selector、父子/依赖/幂等任务及 `MultiAgentRuntimeAdapter`。Supervisor 只依赖 Capability；Runtime Adapter 继续调用现有 Agent Runtime、Tool 权限链和 Usage。

### Phase 13.8：Execution Guard 与 Cost

实现任务数、并行数、深度、轮数、尝试次数、总时长、LLM Calls、Token、估算 Cost 和循环指纹保护。客户端 Policy 只能收紧集中 Settings 中的部署上限。并行 Usage 使用 SQL 原子累加，避免丢失更新。

### Phase 13.9：聚合、冲突和审查

输出先经过 Pydantic Schema 校验。Aggregator 识别重复结果、缺失/失败结果和同字段不一致；冲突写独立记录，不采用最后写入覆盖。Reviewer 返回 pass/revise/human_required，无法自动处理时进入 Phase 12 HITL。

### Phase 13.10：LangGraph

注册 `multi_agent_reconciliation:1.0`：

```text
plan -> Send(worker...) -> aggregate -> review
                                  ├-> finish
                                  └-> interrupt/approval -> resume -> finish
```

Graph 复用现有 Registry、Compiler、PostgreSQL Checkpointer、唯一 thread_id、Worker Claim/Lease 和 Workflow Approval。

### Phase 13.11：API、SSE 和可观测性

新增创建、状态、参与 Agent、子任务、执行、消息、冲突、结果、SSE、取消和恢复 API。所有读取先按可信 `user_id` 获取 Collaboration。SSE 复用 Workflow Event backlog/cursor，并增加计划、任务、聚合和审查事件。日志和数据库执行记录包含 collaboration/task/agent/execution/token/duration 维度。

### Phase 13.12：企业对账和交付

注册 Supervisor、Planner、Data Analysis、Reconciliation、Knowledge、Report、Reviewer 七个定义。默认计划按输入动态选择 Data Analysis、Reconciliation 和 Knowledge；汇总与审查是 Graph 专用节点。

金额归一化、业务键匹配、差异统计和数据质量由 `DeterministicReconciliationService` 执行，结果明确标记 `calculation_source=deterministic_python`。已有订单工具仍明确标记 Mock，不会冒充生产数据；Knowledge Agent 使用真实 RAG 工具。

## 3. 安全边界

- Agent role 不代表用户 RBAC，不能提升权限。
- 实际工具集合仍取部署、用户、Collaboration、Agent、Task 和 Tool Policy 的交集。
- Registry Definition 启动冻结，任务保存版本快照。
- 权限策略异常 fail closed。
- API、Repository 和 Tool 按可信 `user_id` 校验。
- Checkpoint、事件和日志不保存密钥或隐藏推理。
- 当前没有 tenant Claim，只承诺 user scope 隔离。

## 4. 可靠性

- Workflow Task 是调度事实，Collaboration 是业务事实，Checkpoint 是恢复状态。
- 每个 Send 分支创建独立 AsyncSession。
- Task 和 Collaboration 均有幂等键。
- Agent 失败按 Policy 进行有限尝试。
- 单任务独立超时；部分失败结果仍进入聚合。
- 运行中取消在数据库持久化，Worker 完成前再次检查，防止 completed 覆盖 cancelling。
- 冲突通过现有 Approval 和 `Command(resume=...)` 恢复。

## 5. 验证范围

新增测试覆盖：

- Registry、启停、Capability、权限和 Schema。
- DAG 未知依赖、环检测和 Reducer 冲突。
- Guard 预算和循环检测。
- 确定性金额匹配和数据质量。
- 持久化父子/依赖、Execution、Message correlation 和用户隔离。
- Supervisor Graph Send fan-out/fan-in 和 Review。
- Orchestrator 规划、结构化执行、Usage 原子聚合和最终结果。
- API 创建、幂等、查询、OpenAPI 和跨用户隐藏。
- Alembic 单一 Head 与 Docker Compose 配置。

完整验证命令：

```bash
.venv/bin/pytest -q
.venv/bin/alembic heads
docker compose config --quiet
```

最终实测结果（2026-11-27）：

- Python 全量测试：`371 passed`。
- Alembic：`0012_multi_agent_core (head)`，保持单一 Head。
- Docker：`api`、`worker` 镜像构建成功，Compose 启动后 API、PostgreSQL、Redis 健康，Worker 正常运行；API 启动期间已成功执行 `0011_workflow_approval -> 0012_multi_agent_core` 数据库迁移。
- Docker 真实 E2E：Collaboration `6e0cd1ef-000c-475d-9394-502377713772` 最终状态为 `completed`，两个 Worker Agent 均成功完成；输入中的两组跨系统记录得到 `matched_count=1`、`difference_count=1`，差异为 `R-2 amount_mismatch`。
- 该 E2E 的金额匹配由确定性 Python 服务完成，结果标记为 `calculation_source=deterministic_python`，并且 `llm_call_count=0`、`total_tokens=0`，没有使用 Mock 业务数据，也不依赖 Ollama 在线状态。

## 6. 主要文件

```text
app/multi_agent/
app/models/multi_agent.py
app/repositories/multi_agent_repository.py
app/services/multi_agent_service.py
app/schemas/multi_agent.py
app/api/v1/multi_agents.py
migrations/versions/0012_multi_agent_core.py
tests/unit/test_multi_agent_*.py
tests/integration/test_multi_agent_*.py
docs/multi-agent-api.md
```

本地调用步骤和审批示例见 `docs/multi-agent-api.md`。
