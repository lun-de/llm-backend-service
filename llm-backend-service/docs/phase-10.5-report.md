# Phase 10.5：Tool Registry 实施报告

## 1. 本阶段目标

在不复制、不替换现有 `app/tools` 的前提下，把 Phase 5 的基础 Registry 增强为 Agent 可复用的受控工具目录：

- `BaseTool`
- 增强的 `ToolDefinition`
- 增强的 `ToolRegistry`
- `ToolSchemaBuilder`
- `ToolPermissionContext`
- `ToolPermissionPolicy`
- 注册期完整校验
- 按用户权限筛选模型可见工具
- Provider Function Schema 安全导出

本阶段不实现 Phase 10.6 的真实执行耗时、并发策略元数据、结果脱敏和大小限制。

## 2. 为什么增强现有 Registry

Phase 5 已有：

- 工具注册、注销、查询。
- 工具名称唯一。
- Pydantic 参数模型。
- Responses Function Schema。
- Tool Executor 和 `/chat/tool` 集成。

如果在 `app/agent` 下再实现一套 Registry，会造成：

- Chat 与 Agent 使用不同权限规则。
- Function Schema 格式逐渐漂移。
- 同名工具注册两次。
- 安全修复需要维护两份。

因此 Phase 10.5 直接增强 `app/tools`，并保留原来的 `list()`、`schemas(set)`、`get()` 和 `unregister()` 接口。

## 3. 工具定义方式

### 3.1 ToolDefinition

适合简单函数工具：

```text
name
description
arguments_model
handler
allowed_user_ids
permission_policy
enabled
version
tags
```

现有三个订单查询工具继续采用这种方式，无需重写。

### 3.2 BaseTool

适合需要依赖、配置或内部辅助方法的复杂类工具，至少提供：

```text
name
description
arguments_model
parameters_schema
execute(arguments, context)
```

`BaseTool.to_definition()` 会转换成统一的 `ToolDefinition`，Registry 内部始终只保存一种结构。模型永远看不到 BaseTool 实例和 bound method。

## 4. 注册期校验

`ToolSchemaBuilder.validate()` 在注册时检查：

- 名称满足安全格式且不超过 64 字符。
- 描述非空且长度有上限。
- 参数模型必须是 Pydantic `BaseModel` 子类。
- 参数模型必须配置 `extra="forbid"`。
- handler 必须可调用。
- enabled 必须是布尔值。
- version 必须使用受控格式。
- allowed user ID 必须是无空值的 `frozenset`。
- tags 必须是小写安全名称的 `frozenset`。
- 动态权限对象必须实现同步 `is_allowed(context)`。
- Pydantic JSON Schema 必须可生成且根节点为 object。

非法定义抛出 `ToolDefinitionError`。该异常同时兼容 `ValueError`，不会破坏旧测试和调用方。

注册校验先于重复名称检查后的实际写入，失败定义不会污染 Registry。

## 5. Tool Schema Builder

模型只会收到：

```json
{
  "type": "function",
  "name": "tool_name",
  "description": "说明",
  "parameters": {},
  "strict": true
}
```

Builder 会：

- 深拷贝 Pydantic Schema，不修改模型缓存。
- 为根对象和嵌套 Pydantic 对象设置 `additionalProperties=false`。
- 去除描述首尾空白。
- 不导出 handler、permission policy、用户白名单、版本、标签或 Python 对象。

生成格式继续兼容现有 OpenAI/Ollama Responses Function Calling。

## 6. 权限模型

### 6.1 ToolPermissionContext

可信上下文由后端创建：

```text
user_id
conversation_id（可选）
task_id（可选）
roles
```

这些字段不从模型 arguments 合并，模型不能修改当前用户或任务身份。

### 6.2 三层筛选

模型可见工具需要同时通过：

```text
服务配置 allowed_names
  AND tool.enabled
  AND allowed_user_ids（如果配置）
  AND permission_policy.is_allowed（如果配置）
```

动态权限策略发生异常时按拒绝处理，不能因权限系统故障意外开放工具。

### 6.3 两道执行防线

第一道：

```text
ToolRegistry.list_tools/get_schemas
```

只把权限通过的 Schema 发给模型。

第二道：

```text
ToolExecutor.execute
```

即使模型伪造了未展示的工具名，Executor 仍再次检查最终 allowed names 和工具动态权限。

## 7. Registry 接口

管理视角：

```text
register(tool)
unregister(name)
get(name)
list()              # 包含 disabled，供后端管理和审计
```

模型视角：

```text
list_tools(user_context, allowed_names)
get_schemas(user_context, allowed_names)
```

兼容接口：

```text
schemas(allowed_names, permission_context=None)
```

不存在工具仍由 `get()` 抛出 `ToolNotFoundError`，Tool Executor 不可能执行未注册函数。

## 8. Chat、Agent 和 API 集成

### ToolService

根据当前 user/conversation 构造权限上下文，得到最终可用集合。同一集合同时用于：

- 生成模型 Schema。
- Tool Executor allowed names。

### AgentExecutor

根据 user/conversation/task 构造权限上下文，并与 BaseAgent/AgentContext 工具白名单取交集。

### `GET /api/v1/tools`

不再在 Controller 中手写用户过滤，统一调用 Registry `get_schemas()`，避免 API、Chat 和 Agent 权限规则分叉。

## 9. 测试覆盖

最终验收结果（Python 3.12.12）：

- 全量测试：`173 passed`。
- Phase 10.5 工具核心定向覆盖率：`91%`。
- Python 编译检查：`.venv/bin/python -m compileall -q app scripts tests` 通过。

专项测试覆盖：

- 注册、查询、列举、注销。
- 重复名称和非法名称。
- 严格根 Schema 和嵌套 Schema。
- Schema 不泄漏 handler/permission policy。
- 静态用户权限。
- 动态角色策略。
- disabled 工具。
- 权限策略异常时 fail-closed。
- 无权限上下文不暴露受限工具。
- BaseTool 注册和参数 Schema。
- 描述、参数模型、handler、version、tag 注册校验。
- Executor 二次动态权限校验。
- 原 ToolService、Agent Runtime 和 Tool API 回归。

## 10. 代码变更清单

新增：

```text
app/tools/schema.py
docs/phase-10.5-report.md
```

修改：

```text
app/tools/types.py
app/tools/registry.py
app/tools/exceptions.py
app/tools/executor.py
app/tools/__init__.py
app/services/tool_service.py
app/agent/runtime/executor.py
app/api/v1/tools.py
tests/unit/test_tool_registry.py
tests/unit/test_tool_executor.py
README.md
```

没有新增数据库迁移、API 路由、外部依赖或远程工具注册入口。

## 11. 技术取舍

1. 同时支持函数式 ToolDefinition 和类式 BaseTool，兼顾简单工具与复杂依赖工具。
2. Registry 内部统一保存 ToolDefinition，避免两种执行协议。
3. 权限 Policy 必须同步、无副作用，因为 Schema 筛选发生在模型调用前；真正远程授权应先由业务 Service 获取明确权限结果。
4. 权限异常 fail-closed，安全优先于工具可用性。
5. `list()` 是后端管理视图，`list_tools()` 是模型权限视图，避免 disabled 工具从管理目录中“消失”。
6. 不允许运行时通过 API 注册任意函数；工具只能由后端启动代码注册。

## 12. 已知边界

- 当前开发身份只有 user ID，没有正式 IdP 角色；roles 已预留但尚无生产认证来源。
- 动态 Policy 尚无异步远程授权调用，避免在 Registry 内隐式访问网络。
- Tool Executor 的执行策略、真实耗时、敏感字段脱敏、结果大小限制和并发上限属于 Phase 10.6。
- Tool metadata 暂只包含 enabled/version/tags；副作用和幂等性将在 Executor Policy 阶段统一设计。
- 没有开放远程工具注册、插件脚本加载或模型生成函数执行。

## 13. 验收结论

- [x] 支持工具注册、注销、查询和唯一名称。
- [x] 支持 BaseTool 和 Pydantic 参数模型。
- [x] 注册时完整校验工具定义。
- [x] 支持静态与动态用户权限筛选。
- [x] 支持服务端白名单和 disabled 状态。
- [x] 生成 Provider 兼容的严格 Function Schema。
- [x] 模型 Schema 不包含 Python 对象和内部函数。
- [x] 未注册工具不能执行。
- [x] 保持原 Chat Tool 和 Agent Runtime 兼容。
- [x] 未进入 Phase 10.6。

下一步需要用户确认后才能进入 **Phase 10.6：Tool Executor**。
