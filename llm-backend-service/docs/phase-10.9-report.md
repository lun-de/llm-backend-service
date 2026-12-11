# Phase 10.9：Multi-step Execution 实施报告

## 1. 本阶段结论

Phase 10.9 已完成 Planning 与 Agent Runtime、ToolExecutor 的受控编排。调用方只有显式设置 `AgentConfig.enable_planning=True` 时才进入 Planning 模式；默认仍使用 Phase 10.4 的 ReAct Loop，保持已有行为兼容。

Planning 执行链路如下：

```text
用户任务
  -> Planner 生成受控 DAG
  -> 后端校验结构、依赖和工具意向
  -> 选择当前 ready step
  -> 模型为单个步骤生成结果或指定工具 Function Call
  -> ToolExecutor 重新执行权限、参数、超时和结果安全检查
  -> Observation 驱动条件、重试、终止或 replan
  -> 最终模型汇总真实步骤状态与 Observation
```

计划不是代码，计划中的 `tool_name` 仍然只是一种执行意向。PlanExecutor 不执行工具；所有工具调用继续统一进入既有 ToolExecutor。

## 2. 新增执行引擎

新增 `PlanningAgentExecutor`，实现与原 `AgentExecutor` 相同的 Runtime 执行接口，主要职责为：

- 调用 `Planner.create_plan_with_response()` 创建结构化计划。
- 根据 DAG、依赖和条件逐步选择 ready step。
- 维护 pending、ready、running、completed、failed、skipped 状态。
- 对工具步骤生成单工具 Function Call，并交给 ToolExecutor。
- 对纯分析步骤生成受限文本结果，不允许伪装工具调用。
- 保存步骤 Observation，供后续条件判断和结果汇总使用。
- 执行有限重试、失败终止、continue 部分成功和有限 replan。
- 计划结束后，根据真实步骤状态和 Observation 生成最终答复。

本阶段采用稳定拓扑顺序逐步执行 ready steps，保证执行轨迹容易审计。ToolExecutor 的并发能力仍然保留，但 Phase 10.9 不为了并发而改变计划的可观察顺序。

## 3. 工具参数如何产生

Phase 10.8 的 PlanStep 不保存工具参数，避免把 Planner 输出直接当作可执行调用。Phase 10.9 在真正执行某个工具步骤时：

1. 后端只向模型暴露该步骤指定且当前用户有权使用的一个工具 Schema。
2. 使用 `tool_choice="required"`，要求模型通过 Function Calling 产生参数。
3. 要求响应只能包含一个调用，并且工具名称必须与 PlanStep 的 `tool_name` 完全相同。
4. 将模型参数交给 ToolExecutor 重新做 JSON 解析和 Pydantic 校验。
5. ToolExecutor 再次检查动态用户权限、工具白名单、超时、结果大小和敏感字段。

模型返回错误工具、多工具、空调用或非法参数时不会执行任意代码，也不会绕过 ToolExecutor。

## 4. 依赖、条件与顺序执行

`PlanExecutor.prepare_ready_steps()` 继续作为唯一的计划状态协调入口：

- 所有依赖完成或跳过后，步骤才会进入 ready。
- 条件只读取已保存的 Observation，并使用 Phase 10.8 的有限运算符。
- 条件不成立时步骤进入 skipped，不会产生模型调用或工具调用。
- 前置依赖 failed 时，依赖步骤自动进入 skipped。
- 多个步骤同时 ready 时，按稳定拓扑顺序逐个执行。

工具输出在 ToolExecutor 完成脱敏和序列化后才进入 Observation。输入最终模型前还有 24,000 字符的上下文保护；超过限制时省略完整 Observation，保留计划步骤摘要，避免无限扩大模型上下文。

## 5. 失败、重试和部分成功

执行失败按以下规则处理：

- ToolExecutor 标记为 retryable 的超时或执行异常，可以在 `PlanStep.max_retries` 内重试。
- 参数校验失败、权限失败等不可恢复错误不会盲目重试。
- 模型没有按协议返回指定工具调用时视为可恢复的步骤协议失败，但仍受步骤重试上限约束。
- `stop`：任务以 `PLAN_STEP_FAILED` 终止。
- `continue`：失败步骤保持 failed；依赖它的步骤 skipped；无关分支继续执行。
- `replan`：调用 Planner 产生下一版本计划，受 `AgentConfig.max_replans` 限制。
- 已完成步骤在 replan 时必须原样保留，不能被模型删除、修改或重放。

达到 `max_steps` 或 `max_tool_calls` 时任务立即失败，防止模型循环调用。

## 6. 最终结果汇总

计划进入终态后，PlanningAgentExecutor 会向模型提供：

- 原始用户任务和计划目标。
- 每个步骤的 description、status、result_summary 和安全错误摘要。
- 经过 ToolExecutor 处理的 Observation。

汇总请求不携带工具 Schema，模型不能在最终汇总阶段继续调用工具。空响应或带 Tool Call 的汇总响应会以 `PLAN_FINAL_RESPONSE_INVALID` 失败关闭。

最终答复指令明确要求说明失败或跳过步骤，不得虚构未获得的数据。

## 7. Runtime 选择与兼容性

`AgentRuntime.run()` 根据配置选择执行器：

- `enable_planning=False`：继续使用原 `AgentExecutor` 和 ReAct Strategy。
- `enable_planning=True`：使用 `PlanningAgentExecutor`。
- 开启 Planning 但未装配 PlanningAgentExecutor：明确抛出配置错误，不静默退回 ReAct。

Factory 复用同一个进程级 ModelRouter、ToolRegistry 和 ToolExecutor 组装两种执行器，因此两种模式共享完全相同的工具权限和执行策略。

## 8. State、事件与 Usage

`AgentStateMachine` 新增集中更新方法：

- `record_plan_created()`：记录初次计划或 replan 的版本、步骤数和模型 Usage。
- `record_plan_step_started()`：记录计划步骤、尝试次数和工具意向。
- `record_plan_step_completed()`：记录 completed、failed 或 skipped 的公开摘要。

Planner、步骤决策和最终汇总的真实 Token Usage 都会累计到 AgentState。工具调用继续使用原有 TOOL_CALL_STARTED / COMPLETED / FAILED 事件和 call ID 关联。

事件只保存公开摘要，不保存隐藏 Thought、Chain of Thought 或异常堆栈。

## 9. 代码变更清单

新增：

- `app/agent/runtime/planning_executor.py`
- `tests/unit/test_multi_step_execution.py`
- `docs/phase-10.9-report.md`

修改：

- `app/agent/planning/planner.py`
- `app/agent/core/state_machine.py`
- `app/agent/runtime/runtime.py`
- `app/agent/runtime/controller.py`
- `app/agent/runtime/__init__.py`
- `app/agent/factory.py`
- `app/agent/__init__.py`
- `README.md`

## 10. 兼容性与数据变更

- 没有新增数据库表或 Alembic 迁移。
- 没有新增 HTTP API。
- 没有新增第三方依赖。
- 没有引入 LangChain、LangGraph 或 LlamaIndex。
- 没有执行模型生成的 Python、Shell 或 SQL。
- ReAct 默认执行路径保持不变。
- 现有 ToolExecutor、业务工具、RAG 和 Chat API 保持兼容。

## 11. 测试范围

新增测试覆盖：

- 顺序执行和依赖执行。
- 工具步骤 Function Call 和 call ID 关联。
- 纯分析步骤和最终汇总。
- 条件不成立时分支跳过。
- retryable 工具失败的有限重试。
- 不可恢复失败终止。
- continue 策略的失败、跳过与独立分支部分成功。
- replan 及重规划次数限制。
- 未授权计划工具 fail closed。
- 模型返回错误工具时拒绝执行。
- 最大模型步骤数和最大工具调用数。
- 最终汇总协议校验。
- Planning 关闭时继续使用 ReAct。

实际验证结果：

- Phase 10.9 Multi-step 专项测试：`10 passed`。
- Phase 10.8/10.9 Planning 定向测试：`29 passed`。
- Agent、Planning、Tool 与业务工具跨模块回归：`70 passed`。
- 项目全量回归：`212 passed`。
- Planning 与 Multi-step 核心模块定向覆盖率：`91%`；其中 `planning_executor.py` 为 `90%`。
- `python -m compileall -q app scripts tests`：通过。

## 12. 已知边界

- 当前计划快照仍只存在于单次执行内存中；数据库持久化属于 Phase 10.10。
- 当前没有 Agent Run API、任务查询 API 或 SSE；它们属于 Phase 10.11。
- 当前 ready steps 采用稳定顺序执行，没有新增 Planning 层并行调度。
- Planner 调用失败且未形成合法计划时，无法把非法计划内容写入 State，只返回安全错误码。
- Observation 超过上下文限制时，最终模型只获得步骤摘要，完整工具结果仍保留在当前 AgentState 的 tool_results 中。
- Planning 模式依赖 Provider 支持 Structured Output 和 Function Calling。

## 13. 阶段边界

- [x] 完成 Phase 10.9 Multi-step Execution。
- [x] 所有真实工具执行统一经过 ToolExecutor。
- [x] 未进入 Phase 10.10 Agent State 持久化。

下一步需要用户确认后才能进入 **Phase 10.10：Agent State 持久化**。
