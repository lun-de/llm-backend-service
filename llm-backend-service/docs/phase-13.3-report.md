# Phase 13.3：Agent Definition 与 Capability Registry 实施报告

> 实施日期：2026-11-27  
> 阶段状态：已完成  
> 阶段边界：只实现 Agent Definition、Schema/Capability Registry、生命周期可用性与启动装配；未实现数据库、委派、通信、Graph 或 API

## 1. 完成内容

本阶段新增 `app/multi_agent` 领域包，建立了 Multi-Agent 后续阶段共同依赖的稳定 Agent 目录。

### 1.1 Agent Definition

`AgentDefinition` 是冻结的 dataclass，包含：

- `agent_id`、`version`、`agent_name`、`description`、`role`。
- `capabilities`。
- `input_schema`、`output_schema`。
- `enabled`。
- `max_execution_time`、`max_steps`、`max_tool_calls`。
- `allowed_tools`。
- Planning、模型、温度、Prompt 配置。
- 静态用户限制与动态权限策略。
- 不参与权限判断的 Metadata。

Definition 只描述一种 Agent 角色，不代表运行中的 Agent Instance，也不代表一次 Agent Execution。

### 1.2 Agent Schema Registry

`AgentSchemaRegistry` 提供：

- Pydantic Input/Output Schema 注册。
- Schema Key 唯一性校验。
- JSON Schema 启动期生成校验。
- 不可信 Payload 的统一 `model_validate`。
- 冻结后禁止新增或覆盖 Schema。

首版内建通用 `AgentWorkRequest` 和 `AgentWorkResult`，保留结构化结果、引用与警告字段。后续领域 Agent 可以注册更严格的专用 Schema。

### 1.3 Agent Registry

`AgentRegistry` 提供：

- 按 `agent_id + version` 唯一注册。
- 默认版本和唯一版本解析。
- Definition 列表和查询。
- 按 Capability 查询候选 Agent。
- 查询时过滤 disabled/unavailable Agent。
- 查询时应用静态和动态权限策略。
- 权限策略异常时 fail closed。
- 注册时校验 Input/Output Schema 与 Tool 是否存在。
- 启动后冻结 Definition 集合。

Supervisor 后续只需要查询 Capability，不需要 import 或依赖具体 Agent 类。

### 1.4 Lifecycle 与 Availability

Definition 与运行状态已分开：

- `ready`：已启用且依赖健康。
- `disabled`：被配置或运维禁用。
- `unavailable`：已启用但模型、工具或其他依赖当前不可用。

Registry 冻结后仍允许可信运维/健康检查更新启用和健康状态，但不能修改 Agent 的工具、Schema、Prompt 或权限 Definition。

### 1.5 内建 Agent Definition

启动时注册并冻结三个定义：

| Agent | Capability | Tool 上限 |
| --- | --- | --- |
| `knowledge_researcher:1.0` | `research`、`knowledge_retrieval` | `knowledge_search` |
| `reconciliation_analyst:1.0` | `analysis`、`reconciliation` | 三个已有对账查询工具 |
| `result_reviewer:1.0` | `quality_assurance`、`review` | 无工具 |

这些 Definition 已完成配置和依赖校验，但本阶段不会创建执行实例。真正的 Delegation Task、Agent Instance 和 Execution 将在后续阶段实施。

## 2. 应用装配

`create_app()` 现在会通过现有 Tool Registry 构建 `app.state.multi_agent_registry`：

```text
Tool Registry
  -> build_agent_registry()
    -> 注册 Pydantic Schema
    -> 注册并校验 Agent Definition
    -> 冻结 Schema Registry
    -> 冻结 Agent Registry
  -> app.state.multi_agent_registry
```

当前没有新增 API，避免在 Delegation 和持久化尚未完成时暴露不完整接口。

## 3. 安全边界

- Agent Permission Context 必须由后端构造。
- Agent role 是协作角色，不是用户 RBAC 角色。
- 权限策略异常时不会把 Agent 暴露给 Supervisor。
- Definition 的 `allowed_tools` 必须引用现有 Tool Registry 中的真实工具。
- `allowed_tools` 只是 Agent 最大集合，后续执行仍需与用户、任务和 Tool 动态权限取交集。
- Registry 运行期不能新增或替换 Definition，防止协作过程中目录漂移。
- 未引入 tenant 字段，继续遵循项目现有可信 `user_id` 边界。

## 4. 测试

新增 `tests/unit/test_multi_agent_registry.py`，覆盖：

- Agent 注册、默认版本和查询。
- Definition/Schema Registry 冻结。
- 重复 Agent 拒绝。
- 未注册 Schema/Tool 拒绝。
- Agent 禁用、重新启用和健康状态。
- Capability 查询。
- 权限过滤与策略异常 fail closed。
- Input Schema Payload 校验。
- 多个内建 Agent 注册与解耦查询。

验证结果：

```text
新增 Phase 13.3 测试：7 passed
完整项目测试：359 passed
```

Phase 1—Phase 12 的既有功能未发生回归。

## 5. 变更文件

```text
app/multi_agent/__init__.py
app/multi_agent/core/__init__.py
app/multi_agent/core/types.py
app/multi_agent/core/schemas.py
app/multi_agent/registry/__init__.py
app/multi_agent/registry/schema_registry.py
app/multi_agent/registry/registry.py
app/multi_agent/registry/bootstrap.py
app/main.py
tests/unit/test_multi_agent_registry.py
docs/phase-13.3-report.md
```

## 6. 未在本阶段实施

- 没有新增 `multi_agent_*` 数据库表或迁移。
- 没有实现 Delegation Task 和 Agent Selector。
- 没有实现 Agent Message Router。
- 没有创建 Agent Runtime Adapter 或实际 Agent Execution。
- 没有创建 Multi-Agent LangGraph、API 或 SSE。

下一阶段 Phase 13.4 将实现 Collaboration、Delegation Task、Dependency 的持久化模型、状态机、Repository、幂等键和 DAG 校验。
