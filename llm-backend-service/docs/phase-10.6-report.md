# Phase 10.6：Tool Executor 实施报告

## 1. 本阶段目标

在 Phase 5 已有执行器和 Phase 10.5 Registry 的基础上，增强唯一的 `app/tools/executor.py`，不复制第二套工具执行机制：

- 可信 `ToolExecutionContext`。
- 全局 `ToolExecutionPolicy`。
- 单工具与批次限制。
- 真实执行耗时。
- 受控多工具并发。
- 部分成功、部分失败隔离。
- 结果序列化、递归脱敏和字节上限。
- 标准结果结构和原 `call_id` 关联。
- Agent Runtime 真实耗时与可恢复错误接入。

本阶段不开发 Phase 10.7 的 RAG、数据库对账等新业务工具。

## 2. 兼容增强原则

原有 Chat Tool、Agent Runtime 和测试仍使用：

```text
ToolExecutor(registry, timeout_seconds=...)
ToolContext
result.call_id / name / output / error_code / error_message
```

这些接口全部保留。新增的标准接口包括：

```text
ToolExecutionContext
ToolExecutionPolicy
ToolSideEffect
result.tool_call_id / tool_name / data / error
result.execution_time_ms / result_summary / retryable
result.to_standard_dict()
```

## 3. 可信执行上下文

`ToolExecutionContext` 由后端创建，包含：

```text
user_id
conversation_id
task_id
request_id
current_step
roles
cancellation_token
```

模型只提供工具参数，不能覆盖身份、任务、请求、角色和取消令牌。Executor 使用同一可信上下文进行二次权限检查，并将 Agent 的 task/request/step/cancellation 信息传给工具。

## 4. 执行策略

全局 `ToolExecutionPolicy` 控制：

- 默认单工具超时。
- 全局工具并发上限。
- 单批最大调用数量。
- 默认结果最大 UTF-8 字节数。
- 默认敏感字段集合。

每个受信任的后端工具可以声明：

```text
side_effect
concurrency_safe
timeout_seconds
max_result_bytes
sensitive_fields
```

这些元数据只供后端执行器使用，不会进入发送给模型的 Function Schema。

## 5. 安全执行管线

单次调用依次执行：

```text
检查取消
 -> 检查最终 allowed_names
 -> 从 Registry 解析工具
 -> 重新检查用户动态权限
 -> JSON object 校验
 -> Pydantic extra=forbid 校验
 -> 全局并发信号量
 -> 单工具 timeout
 -> 执行后端 handler
 -> jsonable_encoder 标准化
 -> 递归敏感字段脱敏
 -> UTF-8 JSON 字节上限
 -> ToolExecutionResult
```

模型生成的 Python、SQL、函数对象或内部 handler 都不会被执行。

## 6. 并发与数据库 Session 安全

并发采用显式 opt-in：

- `concurrency_safe=False`（默认）：同一轮调用顺序执行。
- `concurrency_safe=True`：允许并发，但仍受全局 Semaphore 限制。
- `non_idempotent_write`：即使错误声明并发安全，也强制顺序执行。

`concurrency_safe=True` 的含义是工具作者保证每次调用资源隔离。数据库/RAG 工具如需并发，必须在每个 handler 调用内创建独立 `AsyncSession`；不能共享请求级 Session。当前三个无状态订单演示工具已明确声明并发安全。

`asyncio.gather` 保持原始调用顺序；每个 `execute()` 会把预期失败独立转换为结果，因此一个工具失败不会丢失其他工具的成功结果。任务取消 `CancelledError` 不会被吞掉。

## 7. 结果安全

结果在进入 Agent State、数据库记录和模型 Observation 之前统一处理：

1. 转换为 JSON 可编码类型。
2. 递归遍历字典和数组。
3. 对默认字段以及工具自定义敏感字段使用 `***` 替换。
4. 按紧凑 JSON 的 UTF-8 实际字节数检查上限。
5. 超限返回 `TOOL_RESULT_TOO_LARGE`，不把截断的不完整业务数据交给模型。

参数校验错误不回传 Pydantic 原始输入详情；未知 handler 异常只返回通用错误，避免密码、Token 或内部堆栈泄漏。

## 8. 错误分类

主要标准错误：

```text
TOOL_NOT_FOUND
TOOL_PERMISSION_DENIED
TOOL_VALIDATION_ERROR
TOOL_TIMEOUT
TOOL_EXECUTION_ERROR
TOOL_RESULT_TOO_LARGE
TOOL_CALL_LIMIT_EXCEEDED
```

超时和未知执行错误标记为 `retryable=true`，但 Executor 本身不做自动重试，避免非幂等操作被隐式重复执行。未来 Planner 是否重试必须结合工具副作用和显式策略决定。

## 9. 配置

新增环境变量：

```dotenv
TOOL_MAX_CONCURRENCY=4
TOOL_MAX_RESULT_BYTES=262144
```

原 `TOOL_TIMEOUT_SECONDS`、`TOOL_MAX_CALLS`、`TOOL_MAX_ROUNDS` 和 `TOOL_ALLOWED_NAMES` 保持不变。

## 10. 测试覆盖

专项测试覆盖：

- JSON、Pydantic 参数和白名单校验。
- 静态与动态用户权限、权限异常 fail-closed。
- 单工具超时和未知异常隔离。
- 真实耗时和标准字段映射。
- 默认和工具自定义敏感字段递归脱敏。
- 结果字节上限。
- 并发执行、顺序保持和全局并发上限。
- 未声明安全工具串行回退。
- 非幂等写工具强制串行。
- 部分成功、部分失败。
- 批次调用上限。
- Chat Tool、Agent Runtime、ReAct 和 Tool API 回归。

最终验收结果（Python 3.12.12）：

- Phase 1—10.6 全量测试：`178 passed`。
- Phase 10.6 专项回归：`37 passed`。
- Tool Executor、Tool Types/Schema 和 Agent Executor 定向覆盖率：`90%`。
- Python 编译检查：`.venv/bin/python -m compileall -q app scripts tests` 通过。

## 11. 代码变更清单

核心修改：

```text
app/tools/types.py
app/tools/executor.py
app/tools/exceptions.py
app/tools/schema.py
app/tools/__init__.py
app/tools/business/order_tools.py
app/agent/runtime/executor.py
app/agent/factory.py
app/services/tool_service.py
app/core/config.py
app/schemas/chat.py
tests/unit/test_tool_executor.py
tests/unit/test_tool_registry.py
.env.example
README.md
```

新增：

```text
docs/phase-10.6-report.md
```

没有新增数据库迁移、API 路由、外部依赖或模型生成代码执行入口。

## 12. 已知边界

- 正式 IdP/RBAC 仍未接入，开发身份边界与 Phase 10.5 相同。
- 工具级自动重试刻意不实现，避免隐式重放副作用。
- 数据库工具的独立 Session 由 Phase 10.7 具体业务工具负责创建；Executor 通过默认串行和显式 opt-in 防止误并发。
- 跨进程并发限制不属于进程内 Semaphore 的能力范围，需要部署层或分布式调度设施。
- 工具执行指标和结构化审计日志将在后续 API/可观测性阶段接入；本阶段结果已提供真实耗时。

## 13. 验收结论

- [x] 参数、权限、白名单和注册检查。
- [x] 单工具超时和异常标准化。
- [x] 真实执行耗时。
- [x] 原始 Tool Call ID 关联。
- [x] 多工具受控并发和顺序保持。
- [x] 部分成功、部分失败隔离。
- [x] 结果序列化、递归脱敏和大小限制。
- [x] 并发数量和批次调用数量限制。
- [x] Agent State 使用真实耗时和 retryable 分类。
- [x] 保持 Phase 1—9、Chat Tool 和 Agent Runtime 兼容。
- [x] 未进入 Phase 10.7。

下一步需要用户确认后才能进入 **Phase 10.7：业务工具开发**。
