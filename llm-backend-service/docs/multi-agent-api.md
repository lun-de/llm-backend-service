# Multi-Agent API 使用说明

## 1. 运行前准备

Multi-Agent 使用已有 Docker Compose 的 PostgreSQL、Redis、API 和独立 Workflow Worker：

```bash
docker compose up --build -d
docker compose ps
docker compose logs -f worker
```

API 容器启动时自动执行 `alembic upgrade head`，最新迁移是 `0012_multi_agent_core`。如果任务包含 `knowledge_base_id`，本地 Ollama 还需要安装 `qwen3:8b` 和 `qwen3-embedding:0.6b`；纯 records 对账由 Python 确定性执行，不依赖模型计算金额。

下面示例使用开发身份 `X-User-ID: dev-user`。生产环境必须接入可信认证，不能继续使用开发 Header。

## 2. 创建任务

```bash
curl -X POST http://localhost:8000/api/v1/multi-agent/tasks \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -H 'X-Request-ID: ma-request-001' \
  -d '{
    "goal":"核对两个系统中的账务记录，说明差异",
    "input":{
      "records":[
        {"record_id":"R-1","amount":"100.00","system":"ledger"},
        {"record_id":"R-1","amount":"100.00","system":"payment"},
        {"record_id":"R-2","amount":"20.00","system":"ledger"},
        {"record_id":"R-2","amount":"18.50","system":"payment"}
      ]
    },
    "policy":{
      "max_tasks":8,
      "max_parallel_agents":2,
      "max_depth":2,
      "max_rounds":2,
      "max_attempts_per_task":2,
      "max_execution_seconds":600,
      "max_llm_calls":16,
      "max_total_tokens":30000,
      "max_estimated_cost":10
    },
    "idempotency_key":"ma-demo-001"
  }'
```

请求 policy 只能小于等于部署级 `MULTI_AGENT_*` 上限。相同用户使用同一个幂等键和相同请求时返回原任务；相同键配不同请求返回 `409 MULTI_AGENT_IDEMPOTENCY_CONFLICT`。

响应中的：

- `data.task.id`：Multi-Agent Collaboration ID，也是后续 Multi-Agent API 的 `task_id`。
- `data.task.workflow_id`：底层 Phase 12 Workflow Task ID，用于查询和处理审批。
- `data.created`：是否创建了新任务。

## 3. 查询协作状态

```bash
TASK_ID=替换为任务ID

curl -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/multi-agent/tasks/$TASK_ID

curl -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/multi-agent/tasks/$TASK_ID/agents

curl -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/multi-agent/tasks/$TASK_ID/subtasks

curl -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/multi-agent/tasks/$TASK_ID/executions

curl -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/multi-agent/tasks/$TASK_ID/messages

curl -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/multi-agent/tasks/$TASK_ID/conflicts

curl -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/multi-agent/tasks/$TASK_ID/result
```

`agents` 在计划创建前返回任务冻结的 Registry 快照，计划创建后返回实际参与者、Capability、子任务和选择原因。

## 4. SSE 事件

```bash
curl -N -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/multi-agent/tasks/$TASK_ID/stream
```

断线重连可以携带最后收到的 sequence：

```bash
curl -N -H 'X-User-ID: dev-user' -H 'Last-Event-ID: 5' \
  http://localhost:8000/api/v1/multi-agent/tasks/$TASK_ID/stream
```

Multi-Agent 事件复用 Phase 12 `workflow_event` 的持久化 backlog、sequence 和 cursor，包含计划创建、Agent 开始/完成/失败、聚合和审查；不会发送 Prompt、隐藏推理、密钥或完整工具原始结果。

## 5. 冲突与人工审批

无法通过确定性规则解决的冲突会使 Collaboration 进入 `awaiting_approval`，底层 Workflow 同时建立审批记录。先取得 Collaboration 的 `workflow_id`：

```bash
WORKFLOW_ID=替换为workflow_id
curl -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/workflows/$WORKFLOW_ID/approvals
```

然后使用返回的审批 ID 和 `row_version` 决策：

```bash
curl -X POST http://localhost:8000/api/v1/workflow-approvals/替换为审批ID/decision \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{"expected_version":1,"decision":"approve","parameters":{},"comment":"已人工核验"}'
```

审批 API 复用 Phase 12 HITL、乐观锁、审计和 `Command(resume=...)`，没有重复建设审批框架。

## 6. 取消与恢复

```bash
curl -X POST -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/multi-agent/tasks/$TASK_ID/cancel

curl -X POST -H 'X-User-ID: dev-user' \
  http://localhost:8000/api/v1/multi-agent/tasks/$TASK_ID/resume
```

运行中取消先持久化请求，Worker 在 Graph/Agent 边界收敛为 `cancelled`。`resume` 只适用于底层 Workflow 已暂停或等待审批等可恢复状态。

## 7. 状态和数据边界

- Collaboration 是多 Agent 业务根对象。
- Delegation Task 是 Supervisor 分配的结构化子任务。
- Agent Execution 是子任务的一次实际尝试。
- `AgentTask` 仍表示单 Agent Runtime 明细，不与 Delegation Task 混用。
- Workflow Task 负责 LangGraph 调度和恢复，不代替 Collaboration。
- Agent Message 是协议消息，不进入普通 Conversation。
- Checkpoint 只保存紧凑 Graph State，数据库业务表仍是任务事实来源。

当前系统只承诺可信 `user_id` 隔离，不宣称具备 tenant/RBAC。

