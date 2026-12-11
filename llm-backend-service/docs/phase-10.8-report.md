# Phase 10.8：Task Planning 实施报告

## 1. 本阶段结论

Phase 10.8 已完成结构化任务规划能力，新增 `Planner`、`PlanSchema`、`PlanStep`、有限条件模型和 `PlanExecutor`。Planner 复用项目现有 `ModelRouter` 与 Provider Structured Output 生成 JSON 计划，后端再通过 Pydantic、DAG 校验和工具授权集合进行二次验证。

本阶段只负责“生成计划”和“协调计划状态”，**不会执行任何工具**。计划步骤中的 `tool_name` 只是模型提出的工具意向，不等于授权，更不等于工具已经运行。把 ready step 接入 `ToolExecutor` 属于 Phase 10.9。

## 2. 核心模块

### 2.1 `models.py`：结构化计划协议

核心类型如下：

- `PlanSchema` / `AgentPlan`：完整计划快照，包含目标、版本、重规划次数和步骤集合。
- `PlanStep`：单个步骤的不可变快照，包含依赖、状态、工具意向、重试次数和失败策略。
- `PlanCondition`：受限的声明式条件，只允许读取前置步骤 observation 中的安全 dotted path。
- `PlanStepStatus`：`pending`、`ready`、`running`、`completed`、`skipped`、`failed`。
- `PlanFailurePolicy`：`stop`、`continue`、`replan`。

计划模型采用 Pydantic v2 严格约束：

- 禁止未声明字段，计划快照为 frozen model。
- 步骤 ID、工具名和条件字段路径只能使用安全格式。
- 步骤 ID 必须唯一，依赖必须存在，不能自依赖。
- 使用拓扑排序检查循环依赖，计划必须是 DAG。
- 条件只支持 `eq`、`ne`、`gt`、`gte`、`lt`、`lte`、`exists` 和字面量，不接受 Python 表达式。
- 自然语言字段拒绝代码块、常见 Python 执行代码和 SQL 语句。
- 状态与结果必须一致，例如 completed 必须有结果摘要，failed 必须有错误信息。

`PlanSchema.response_format()` 会生成严格 JSON Schema，并递归设置 `additionalProperties: false`，供支持 Structured Output 的 Provider 使用。

## 3. Planner 工作方式

`Planner.create_plan()` 的执行链路为：

1. 后端把任务、最大步骤数和允许引用的工具名写入受控指令。
2. 通过 `ModelRouter.generate()` 调用现有模型 Provider，场景名为 `agent_planning`。
3. 请求通过 `GenerationRequest.text_format` 携带 `PlanSchema` 的严格 JSON Schema。
4. 将模型返回文本再次交给 `PlanSchema.model_validate_json(..., strict=True)` 校验。
5. 校验最大步骤数、计划版本、重规划次数、初始状态和工具授权集合。
6. 若模型同时返回 Tool Call，则直接拒绝；Planner 不能借规划过程执行工具。

模型输出始终按**不可信输入**处理。Structured Output 只提高格式稳定性，不能代替后端的业务校验、权限校验和状态校验。

## 4. DAG、条件与状态协调

`PlanExecutor` 是计划状态协调器，不是工具执行器。它提供：

- `execution_order()`：返回稳定的 DAG 拓扑顺序。
- `prepare_ready_steps()`：在依赖完成后把步骤推进为 ready。
- `start_step()`、`complete_step()`、`fail_step()`：执行受控状态迁移。
- `retry_step()`：在 `max_retries` 范围内将失败步骤重新置为 pending。
- `should_stop()`、`needs_replan()`、`is_terminal()`：输出运行时控制信号。

条件计算只读取调用方传入的 observation 映射，并沿安全字段路径取值，不使用 `eval`、脚本或 SQL：

- 条件成立：步骤进入 ready。
- 条件不成立：步骤自动进入 skipped。
- 前置依赖 failed：依赖该步骤的后续步骤进入 skipped。
- `stop` 失败策略：计划发出停止信号。
- `continue` 失败策略：其他不依赖该失败步骤的分支仍可继续。
- `replan` 失败策略：计划发出重规划信号。

## 5. Retry 与 Replan

每个步骤都记录 `attempts` 与 `max_retries`。只有 failed 步骤可以重试，超过限制后会拒绝状态迁移。

`Planner.replan()` 会把当前计划作为不可信摘要提交给模型，并要求：

- 新计划版本必须等于当前版本加一。
- 重规划次数不能超过 `AgentConfig.max_replans`。
- 已完成步骤必须原样保留，不能删除、修改或重放。
- 新增或未完成步骤必须回到干净的 pending 状态，不能伪造 completed、running、failed、结果或错误。
- 所有工具意向仍必须属于后端提供的授权集合。

`PlanExecutor.apply_replan()` 会在后端再次检查以上不变量，并由后端递增 `replan_count`，不信任模型填写执行计数。

## 6. 权限与安全边界

Phase 10.8 延续既有 Tool 权限模型：

- Planner 只看到调用方传入的 `allowed_tool_names`。
- `ensure_tools_allowed()` 会拒绝引用授权集合之外工具的计划。
- `tool_name` 不携带工具参数，也不触发 Registry 或 handler。
- Planner 与 PlanExecutor 都不依赖、也不调用 `ToolExecutor`。
- 真正执行时仍须重新经过 Phase 10.5/10.6 的 Registry 筛选和统一 Tool Execution Policy；这部分编排留到 10.9。

因此，模型不能通过生成一个带工具名称的计划绕过后端权限。

## 7. 配置与装配

`AgentConfig` 新增：

```python
max_plan_steps: int = 20
max_replans: int = 2
```

其中 `max_plan_steps` 的允许范围为 1—50，`max_replans` 的允许范围为 0—5。`factory.py` 新增 `get_planner()`，并从 `app.agent` 导出 Planning 公共类型。

## 8. 兼容性与数据变更

- 没有新增数据库表或 Alembic 迁移。
- 没有新增 HTTP API。
- 没有新增第三方依赖。
- 没有改变现有 Chat、RAG、Agent Runtime、ReAct 或 Tool API 行为。
- 默认 `enable_planning=False`，已有运行链路不会被自动切换到 Planning。

## 9. 验证结果

本阶段验证包括：

- Planning 单元测试：重复/缺失/自依赖/循环依赖、代码与 SQL 拒绝、安全条件、严格 JSON Schema、工具白名单、步骤上限、伪造状态、异常模型响应、重规划、拓扑顺序、条件分支、失败/重试/replan、已完成步骤保护，以及“不执行工具”边界。
- Agent/Tool 跨模块回归。
- 全量 pytest 回归。
- `compileall` 编译检查。
- Planning 新增模块定向覆盖率。

实际验证结果：

- Planning 单元测试：`19 passed`。
- Agent/Tool 跨模块回归：`52 passed`。
- 项目全量回归：`202 passed`。
- Planning 新增模块定向覆盖率：`91%`（models `90%`、executor `93%`、planner `91%`）。
- `python -m compileall -q app scripts tests`：通过。

## 10. 已知边界

- 本阶段没有把 Planner 接入 Agent Runtime 主循环。
- 本阶段没有把 ready steps 转换为 Tool Call，也没有生成或执行工具参数。
- 当前有限条件只支持 observation 字段与字面量比较，不支持复杂布尔表达式。
- 当前计划状态保存在内存快照中，没有新增计划持久化表。
- Provider 必须能够返回符合严格 JSON Schema 的 JSON；不符合时会失败关闭，不会尝试执行宽松解析结果。
- 计划步骤可以表达并行就绪，但真正的并行工具执行仍由后续 Runtime 编排和既有 Tool Execution Policy 决定。

## 11. 阶段边界

- [x] 完成 Phase 10.8 Task Planning。
- [x] Planner 与 PlanExecutor 均不执行工具。
- [x] 未进入 Phase 10.9。

下一步需要用户确认后才能进入 **Phase 10.9：Planning 与 Agent Runtime/ToolExecutor 编排集成**。
