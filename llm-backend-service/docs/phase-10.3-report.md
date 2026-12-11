# Phase 10.3：Agent Runtime 与 Agent Loop 实施报告

## 1. 本阶段目标

Phase 10.3 在 Phase 10.2 不可变 State 之上实现最小、安全、Provider 无关的 Agent 执行引擎：

- `BaseAgent`
- `AgentRuntime`
- `AgentExecutor`
- `ExecutionController`
- `CancellationToken`
- 进程级 Runtime Factory

本阶段不实现 ReAct 专用 Prompt、Planner、工具元数据增强、数据库持久化或 HTTP/SSE API。

## 2. 模块结构

```text
app/agent/
├── factory.py
└── runtime/
    ├── __init__.py
    ├── base.py
    ├── controller.py
    ├── executor.py
    └── runtime.py
```

职责：

| 模块 | 职责 |
| --- | --- |
| `BaseAgent` | 声明系统指令、工具白名单、温度能力和 Provider 请求构造 |
| `AgentRuntime` | 创建 task/state/deadline，并作为上层调用入口 |
| `AgentExecutor` | 驱动模型决策、工具执行、Observation 回传和终止判断 |
| `ExecutionController` | 总超时、主动取消、活动任务和最新 State 跟踪 |
| `factory` | 进程级共享 Runtime，保证未来取消接口能找到活动任务 |

## 3. Agent Loop

```text
create pending state
 -> start running state
 -> check cancel / max steps
 -> emit agent_thinking
 -> ModelRouter.generate
 -> record step + provider output + real Usage
 -> validate response protocol
    -> final text: complete
    -> tool calls: pre-check max tool calls
       -> record each tool_call_started
       -> existing ToolExecutor.execute_many
       -> record success/failure observations
       -> append provider output_items
       -> append matching function_call_output
       -> next model round
```

终止条件：

- 模型返回非空最终文本。
- 达到 `max_steps`。
- 下一批工具会超过 `max_tool_calls`。
- 达到 Agent 总超时。
- 用户主动取消活动任务。
- Provider 或执行过程发生不可恢复错误。
- 模型返回空响应或不一致的 Function Calling 协议。

## 4. Function Calling 协议

Runtime 复用现有稳定领域协议：

- 模型工具 Schema 来自现有 `ToolRegistry.schemas()`。
- 工具意图来自 `LLMResponse.tool_calls`。
- Provider 原始续接项来自 `LLMResponse.output_items`。
- 结果由现有 `ToolExecutor.model_output()` 编码。
- 下一轮输入顺序严格为：原输入 → Provider `output_items` → 对应 `function_call_output`。
- 每个输出保留原始 `call_id`。

Runtime 不猜测或重新实现 OpenAI SDK 类型。它还会校验：

- call ID 和工具名非空。
- 同轮 call ID 唯一。
- `output_items` 中的 function call ID 必须与解析结果顺序一致。
- 有工具调用时 Provider output 不能为空。

协议异常会以 `AGENT_PROVIDER_PROTOCOL_ERROR` 等安全错误结束，而不是执行不确定的工具调用。

## 5. 模型消息与 Conversation History

`AgentExecutor` 在第一次模型调用时组合：

```text
AgentContext.conversation_history
当前 original_input
```

Conversation History 只作为模型输入，不写入 Agent State 的执行消息。后续模型轮次只追加本任务产生的 Provider output 和 Tool output，从而保持会话历史与 Agent 执行状态隔离。

## 6. 模型路由和温度

- 使用 `ModelRouter.select_model(scenario="agent")`。
- 显式 `AgentConfig.model` 优先。
- 实际调用继续通过 `ModelRouter.generate()`，保留现有 Provider 路由和失败降级规则。
- `temperature` 只有 `BaseAgent.supports_temperature=True` 时才写入 `GenerationRequest`，否则省略。
- 每次模型调用的真实 Usage 都累计到 Agent State；即使响应为空或协议非法，也记录已经发生的步骤和 Token。

`max_retries` 不用于重放整个 Agent Loop。Provider 已有自己的有限网络重试；整轮重放可能重复有副作用的工具。后续只有明确可恢复、幂等的步骤才能使用 Agent 级重试。

## 7. 工具调用安全

当前 Agent Runtime 复用现有 Tool Registry/Executor 的：

- 注册工具限制。
- 服务端白名单。
- 用户权限。
- JSON 与 Pydantic 参数校验。
- 单工具超时。
- 异常归一化。
- 多工具并发和结果顺序保持。

工具集合是 `AgentContext.allowed_tool_names` 与 `BaseAgent.allowed_tool_names` 的交集。空集合表示不向模型暴露任何工具。

`ToolContext.conversation_id` 已调整为可选，因为 Agent 允许无会话运行；普通 `/chat/tool` 仍传入真实 conversation ID。

`tool_call_count` 在 `tool_call_started` 时增加，而不是等结果返回后增加。这保证任务在工具执行中被取消或超时时，状态仍能准确记录已经开始的调用。工具结果只能关联已经开始且尚未记录结果的 call ID。

Phase 10.3 暂未改造 Tool Executor 的耗时字段，因此 Agent Tool Result 的 `execution_time_ms` 暂为 0；真实单工具耗时在 Phase 10.6 实现，不用伪造值。

## 8. 总超时与主动取消

`ExecutionController` 为每个活动任务保存：

```text
CancellationToken
asyncio.Task
latest AgentState snapshot
request_id
```

总超时使用 `asyncio.timeout` 包围整个 Executor。超时会取消仍在等待的模型/工具协程，并基于最新快照返回 `AGENT_TIMEOUT` failed 终态。

主动取消流程：

```text
runtime.cancel(task_id)
 -> set CancellationToken
 -> cancel worker task
 -> Controller distinguishes explicit cancellation
 -> latest state -> cancelled
 -> remove active handle
```

上层调用协程自身被取消、但 token 未设置时，Controller 会继续传播 `CancelledError`，不会伪装成用户主动取消。

本阶段取消注册表是进程内能力，不声称支持多 Worker 或多副本跨进程取消。

## 9. 错误模型

| 场景 | AgentError code |
| --- | --- |
| 空模型响应 | `AGENT_EMPTY_MODEL_RESPONSE` |
| 工具 call ID/名称非法 | `AGENT_INVALID_TOOL_CALL` |
| 重复 call ID | `AGENT_DUPLICATE_TOOL_CALL_ID` |
| Provider Function Calling 不一致 | `AGENT_PROVIDER_PROTOCOL_ERROR` |
| 超过步骤 | `AGENT_MAX_STEPS_EXCEEDED` |
| 超过工具调用 | `AGENT_MAX_TOOL_CALLS_EXCEEDED` |
| 总超时 | `AGENT_TIMEOUT` |
| Provider 异常 | 保留标准化 Provider code |
| 未预期内部异常 | `AGENT_EXECUTION_ERROR` |

Provider 和内部异常不会把原始上游消息、堆栈或密钥写入 State/Event。

## 10. 测试场景

新增 Runtime 测试覆盖：

- 无工具普通最终回答。
- Conversation History 输入顺序。
- 支持温度与不支持温度的能力边界。
- 单工具调用和原始 call ID 回传。
- 同轮多工具调用。
- 连续多轮工具调用。
- 最大执行步数。
- 最大工具调用次数，执行前拒绝整批。
- Agent 总超时。
- 用户主动取消和活动任务清理。
- Provider 异常脱敏和错误分类。
- 空响应仍记录步骤和 Usage。
- Provider tool output call ID 不一致时拒绝执行。

## 11. 代码变更清单

新增：

```text
app/agent/factory.py
app/agent/runtime/__init__.py
app/agent/runtime/base.py
app/agent/runtime/controller.py
app/agent/runtime/executor.py
app/agent/runtime/runtime.py
tests/unit/test_agent_runtime.py
docs/phase-10.3-report.md
```

修改：

```text
app/agent/__init__.py
app/agent/core/state.py
app/agent/core/state_machine.py
app/tools/types.py
tests/unit/test_agent_core.py
README.md
```

没有新增数据库模型、迁移、API 路由或外部依赖。

## 12. 已知边界

- 当前 `BaseAgent` 只使用基础系统指令，ReAct Strategy 属于 Phase 10.4。
- 尚未实现 Planner 和 Multi-step Plan。
- Runtime State 尚未持久化，进程重启会丢失活动状态。
- 取消仅支持当前进程。
- 尚无 Agent HTTP/SSE API。
- Tool Executor 的真实执行耗时、脱敏、并发策略元数据属于 Phase 10.6。
- Runtime 不会重试整个有工具副作用的执行轮次。
- Token 已在 State 内正确累计，但写入 `llm_request_log` 的集成将在后续 Runtime 持久化/Service 编排阶段完成。

## 13. 实际验收结果

```text
Phase 10.2 + 10.3 Agent 单元测试：19 passed
项目全量测试：161 passed
Agent Core + Runtime 覆盖率：87%（branch coverage enabled）
Python compileall：通过
Python：3.12.12
```

## 14. 验收结论

- [x] 实现 BaseAgent、AgentRuntime、AgentExecutor、ExecutionController。
- [x] 复用当前 Provider Function Calling 转换。
- [x] 保留原始 tool call ID 和 output items。
- [x] 支持普通回答、单工具、多工具和连续工具。
- [x] 支持最大步骤和最大工具调用限制。
- [x] 支持 Agent 总超时和主动取消。
- [x] 处理空响应、协议异常、Provider 异常和内部异常。
- [x] 不破坏原 ChatService 与 ToolService。
- [x] 未进入 Phase 10.4。

下一步需要用户确认后才能进入 **Phase 10.4：ReAct Strategy**。
