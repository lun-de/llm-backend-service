# Phase 10.2：Agent Core 与 Agent State 实施报告

## 1. 本阶段目标

Phase 10.2 将 Phase 10.1 的领域设计落成可复用、可序列化、可测试的 Agent Core，但不实现 Agent Loop、ReAct、Planner、工具增强、数据库持久化或 API。

本阶段实现：

- `AgentConfig`
- `AgentStatus`
- `AgentState`
- `AgentEvent` / `AgentEventType`
- `AgentResult`
- `AgentContext`
- `AgentExecutionContext`
- `AgentMessage`
- `AgentToolResult`
- `AgentError`
- `AgentUsage`
- `AgentStateMachine`

## 2. 模块结构

```text
app/agent/
├── __init__.py
└── core/
    ├── __init__.py
    ├── config.py
    ├── context.py
    ├── events.py
    ├── messages.py
    ├── result.py
    ├── state.py
    └── state_machine.py
```

Core 不依赖 FastAPI、SQLAlchemy、OpenAI SDK、具体 Provider、RAG 或工具 Handler，因此后续 Runtime 可以通过这些稳定领域类型编排，而不会让基础状态模型绑定基础设施。

## 3. 核心设计

### 3.1 不可变状态快照

所有 Core Pydantic 模型使用：

```python
ConfigDict(extra="forbid", frozen=True)
```

- `extra="forbid"` 拒绝未声明字段，防止状态悄悄混入不可审计数据。
- `frozen=True` 禁止普通业务代码直接给 State 字段赋值。
- tuple 保存消息、事件和工具结果，避免 list 原地追加。
- 状态机每次返回经过完整 Pydantic 校验的新 State，原快照保持不变。

### 3.2 单一状态更新入口

`AgentStateMachine` 是唯一更新入口，当前提供：

```text
create
start
record_thinking
record_tool_call_started
record_model_step
record_tool_results
complete
fail
cancel
```

状态机同时维护：

- 生命周期状态。
- 当前步骤和工具调用数。
- 消息、工具结果与累计 Token。
- updated_at。
- 事件序号和对应事件。

因此不会出现“状态已完成但没有 completed 事件”或“工具结果已加入但计数未变化”等分散更新问题。

### 3.3 生命周期

```text
pending -> running -> completed
                   -> failed
pending/running    -> cancelled
```

completed、failed、cancelled 都是不可逆终态。取消允许发生在 pending，便于后续 API 取消尚未开始的任务。

### 3.4 状态不变量

`AgentState` 每次构造和更新都会校验：

- `updated_at >= created_at`。
- `tool_call_count` 等于已产生的 `tool_call_started` 事件数，工具结果不能超过已开始调用数。
- 所有事件的 `task_id` 必须属于当前任务。
- 事件 sequence 必须从 1 连续递增。
- completed 必须有 final answer 且没有 error。
- failed 必须有 error 且没有 final answer。
- 非 completed/failed 状态不能提前携带 final answer/error。

`AgentResult` 也独立重复校验终态，避免绕开 `from_state()` 直接构造非法 API 结果。

### 3.5 Conversation 与 Agent State 隔离

`AgentContext.conversation_history` 保存可选的历史输入，`AgentState.messages` 只保存本次 Agent 执行消息。

创建 State 时只把本次 `original_input` 写入执行消息，不复制 Conversation History，也不把长期 Memory 放进 State。后续 Runtime 可以在构造模型 Prompt 时读取二者，但持久化、事件和生命周期仍互相独立。

### 3.6 不暴露隐藏推理

`agent_thinking` 事件只表达“正在分析”的状态摘要。`AgentEvent.data` 会递归拒绝以下字段，包括嵌套对象：

```text
thought
thoughts
reasoning
chain_of_thought
chain-of-thought
```

事件可以保存工具名、call ID、成功状态、耗时和错误码，但不能保存模型私有推理文本。

### 3.7 可序列化执行上下文

`AgentExecutionContext` 只保存 task/user/request ID、AgentConfig、开始时间和 deadline。取消令牌、AsyncSession、Service 实例等运行时对象不塞入 Pydantic State，后续由 `ExecutionController` 独立持有。

这样 Agent State 可以安全 JSON 序列化，也不会意外持久化数据库连接或内部服务对象。

## 4. 技术取舍

1. 状态模型采用不可变快照，而不是可变对象加零散 setter，换取更强审计性和可测试性。
2. 状态机使用 `model_validate` 重建完整对象，而不是 `model_copy(update=...)`，因为后者默认不会重新验证更新字段。
3. Phase 10.2 暂不定义 Plan 模型；Planning 属于 Phase 10.8，避免提前形成不完整协议。
4. Core 不持有 `asyncio.Event` 等取消对象，保持领域状态可序列化；Runtime 阶段负责运行时资源。
5. 工具结果保存标准化 JSON 数据，不保存异常对象或函数引用。

## 5. 代码变更清单

新增：

```text
app/agent/__init__.py
app/agent/core/__init__.py
app/agent/core/config.py
app/agent/core/context.py
app/agent/core/events.py
app/agent/core/messages.py
app/agent/core/result.py
app/agent/core/state.py
app/agent/core/state_machine.py
tests/unit/test_agent_core.py
docs/phase-10.2-report.md
```

修改：

```text
README.md
```

没有新增 ORM、迁移、API 路由、环境变量或 Docker 依赖。

## 6. 测试覆盖

Phase 10.2 新增测试覆盖：

- Config 边界、未知字段、冻结和 JSON 往返。
- Conversation History 与 Agent State 分离。
- ExecutionContext deadline 和时区校验。
- State 创建、启动、thinking、步骤更新和 Usage 聚合。
- 多工具部分成功/失败、call ID 和事件关联。
- completed/failed/cancelled 三种终态和 Result 映射。
- 终态不可逆、非法状态 payload 拒绝。
- 隐藏推理字段递归拒绝。
- State JSON 序列化往返。
- 跨 task 事件、错误工具计数等不一致状态拒绝。

## 7. 对 Phase 1—9 的影响

新增 Agent Core 没有被现有应用工厂、Router、Service 或 ORM 导入，不改变现有请求链路。全量回归测试用于确认 Phase 1—9 行为不受影响。

实际验收结果：

```text
Phase 10.2 单元测试：9 passed
项目全量测试：151 passed
Agent Core 覆盖率：86%（branch coverage enabled）
Python compileall：通过
Python：3.12.12
```

## 8. 已知边界

- 尚未实现 Agent Runtime 和模型循环。
- 尚未把现有 Tool Result 转换为 AgentToolResult。
- 尚未实现真实取消令牌或总超时 Controller。
- State 目前只存在内存中，尚未持久化。
- 尚未实现 Planner/Plan State。
- 事件数据大小、脱敏策略和数据库字段限制将在 Tool Executor 与持久化阶段继续增强。
- Pydantic frozen 是对象级保护；JSON 字典字段仍应只通过状态机传入，后续持久化边界会深拷贝/序列化隔离。

## 9. 验收结论

- [x] 使用 Pydantic v2 定义全部 Phase 10.2 Core 类型。
- [x] Agent State 可以 JSON 序列化和恢复。
- [x] 状态更新有唯一、明确的方法。
- [x] 状态生命周期和终态不可逆。
- [x] Conversation History 与 Execution State 分离。
- [x] 未引入长期 Memory。
- [x] 事件不暴露模型隐藏推理。
- [x] 新增单元测试。
- [x] 未进入 Phase 10.3。

下一步需要用户确认后才能进入 **Phase 10.3：Agent Runtime 与 Agent Loop**。
