# Workflow API 使用说明

## 创建对账任务

```bash
curl -X POST http://localhost:8000/api/v1/workflows \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{
    "workflow_type":"reconciliation",
    "input":{"sources":["mock"],"approval_threshold":0.7},
    "idempotency_key":"reconciliation-001"
  }'
```

返回的 `task.id` 是后续路径中的 `workflow_id`。

## 查询与订阅

```bash
curl -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/workflows/{workflow_id}
curl -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/workflows/{workflow_id}/result
curl -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/workflows/{workflow_id}/executions
curl -H 'X-User-ID: dev-user' 'http://localhost:8000/api/v1/workflows/{workflow_id}/events?after_sequence=0'
curl -N -H 'X-User-ID: dev-user' -H 'Last-Event-ID: 0' http://localhost:8000/api/v1/workflows/{workflow_id}/events/stream
```

## 审批

```bash
curl -H 'X-User-ID: dev-user' http://localhost:8000/api/v1/workflows/{workflow_id}/approvals

curl -X POST http://localhost:8000/api/v1/workflow-approvals/{approval_id}/decision \
  -H 'Content-Type: application/json' \
  -H 'X-User-ID: dev-user' \
  -d '{"expected_version":1,"decision":"approve","parameters":{},"comment":"同意"}'
```

可编辑参数只允许 `risk_threshold`、`operation_limit`、`reason`。`X-User-ID` 仅用于本地开发，生产环境必须接入真实认证。

## 控制

```text
POST /api/v1/workflows/{workflow_id}/pause
POST /api/v1/workflows/{workflow_id}/resume
POST /api/v1/workflows/{workflow_id}/cancel
```

