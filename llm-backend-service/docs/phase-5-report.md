# Phase 5 完成报告：Ollama Qwen 与 Function Calling

## 1. 阶段结论

Phase 5 已完成，并已使用本机 Ollama `qwen3:8b` 和 Docker 内的真实 API 做端到端验收。

当前服务支持：

- `LocalQwenProvider`：通过 Ollama OpenAI-compatible Responses API 调用本地 Qwen。
- Tool Registry：注册、注销、查询和严格 JSON Schema。
- Tool Executor：JSON/Pydantic 参数校验、白名单、用户权限、超时和异常隔离。
- Function Calling 循环：多工具并发、连续多轮调用、调用次数/轮次限制。
- 结构化审计：`tool_call`、`tool_result` 和最终助手文本均保存到 PostgreSQL。
- 两个公共接口：`POST /api/v1/chat/tool`、`GET /api/v1/tools`。

本阶段没有进入 Phase 6 Structured Output。

## 2. Local Qwen Provider

`LocalQwenProvider` 复用 `OpenAIProvider` 已有的 Responses 请求转换、重试、并发限制、Usage、工具调用和 SSE 解析，只覆盖 Ollama 特有配置：

```text
宿主机： http://127.0.0.1:11434/v1
Docker：  http://host.docker.internal:11434/v1
模型：    qwen3:8b
API Key：ollama（兼容客户端要求的非敏感占位值）
reasoning.effort：none
```

Qwen3 默认关闭 thinking，避免思考过程占用工具选择和最终回答的输出预算。`docker-compose.yml` 使用独立的 `DOCKER_LOCAL_QWEN_BASE_URL`，防止把容器自身的 `127.0.0.1` 错当成宿主机。

## 3. Function Calling 协议

实现遵循 OpenAI 官方 [Function calling 指南](https://developers.openai.com/api/docs/guides/function-calling)：

```text
用户消息 + tools
  → 模型返回 function_call（可能有多个）
  → 后端按 Registry 查找并执行函数
  → 为每个调用生成相同 call_id 的 function_call_output
  → 模型原始 response.output + 工具结果追加到下一轮 input
  → 重复，直到模型返回不含工具调用的最终文本
```

`call_id` 是一次工具调用的关联键。即使同一轮调用三个相同名称的函数，也必须依靠它把每个结果准确交还给模型，不能按函数名或数组下标猜测。

模型的原始 `response.output` 也会原样转换为普通字典并传入下一轮。这样不仅保留 `function_call`，也兼容 Provider 可能返回的其他必要 output item。

## 4. Registry 与模型的安全边界

模型只能“建议调用”，不能直接执行任何程序。真正的执行权始终在后端：

1. Registry 中不存在的工具不能执行。
2. 配置白名单之外的工具不向模型公开，也不能执行。
3. `allowed_user_ids` 可以进一步限制具体用户。
4. 参数必须是 JSON Object，并通过 Pydantic 严格校验。
5. 单个工具受 `TOOL_TIMEOUT_SECONDS` 限制。
6. 整次请求受 `TOOL_MAX_CALLS` 和 `TOOL_MAX_ROUNDS` 限制。
7. Handler 异常会转成稳定错误码，原始内部异常不返回给模型或客户端。

后端绝不执行模型生成的任意 Python 代码，也不执行模型生成的任意 SQL。后续接入真实数据库时，工具 Handler 仍应调用参数化 Repository 或受控业务 API。

## 5. 第一版业务工具

| 工具 | 输入 | 输出 |
|---|---|---|
| `query_order_count` | `date: YYYY-MM-DD` | 订单数量 |
| `query_order_amount` | `date: YYYY-MM-DD` | CNY 金额字符串 |
| `query_reconciliation_status` | `date: YYYY-MM-DD` | 对账状态 |

当前数据由确定性模拟算法产生，目的是验证真实的注册、选择、校验、执行和结果回传架构。替换为真实数据源时只需要修改 Handler，不需要改变 Function Calling 协议。

## 6. 消息与上下文

一次工具聊天会保存：

```text
user/text
assistant/tool_call
tool/tool_result
assistant/text
```

如果模型连续调用多轮工具，中间的 `tool_call + tool_result` 会成对出现。工具消息用于审计，不会作为普通对话文本再次进入上下文；`MessageRepository.list_recent_text()` 和 `ContextService` 都只选取 `message_type=text`。

一次工具聊天可能请求模型多次，响应中的 Usage 是所有模型请求 Usage 的合计，并以一条 LLM Request Log 记录。

## 7. 自动化测试

执行结果：

```text
47 passed
应用总体覆盖率：91%
```

新增覆盖包括：

- Local Qwen 普通响应、流式响应、Ollama 地址、占位 Key 和 reasoning 配置。
- Registry 注册、重复保护、注销、查询和严格 Schema。
- 非法 JSON、Pydantic 类型错误、白名单、用户权限、超时和 Handler 异常。
- 同轮多工具并发及返回顺序。
- 连续多轮工具调用、`function_call_output`、`call_id` 和 Usage 聚合。
- 工具消息与最终回答持久化、上下文排除工具审计消息。
- `/api/v1/tools`、`/api/v1/chat/tool` 和跨用户会话隔离。
- 所有自动化测试均使用 Stub/Fake，不访问真实 OpenAI，也不需要 OpenAI Key。

## 8. Docker 与 Ollama 实机验收

2026-11-12 在本机完成以下验收：

- Python：`3.12.12`
- Ollama：`0.40.14`
- 模型：`qwen3:8b`
- API、PostgreSQL、Redis：全部 `healthy`
- `alembic check`：`No new upgrade operations detected`
- 容器访问 `http://host.docker.internal:11434/v1/models`：识别到 `qwen3:8b`
- 普通聊天：返回“普通调用正常”
- SSE：返回合法的 `message_start`、多个 `content_delta`、`message_end`

真实工具请求：

```text
请务必调用提供的工具，查询 2026-11-12 的订单数量、订单金额和对账状态，
并用一句中文总结三个真实工具结果。
```

Qwen 实际产生三个不同 `call_id`，后端执行三个工具后返回：

```text
订单数量：2932
订单金额：17399.32 CNY
对账状态：completed
最终回答：2026-11-12 的订单数量为 2932，订单总金额为 17399.32 元，对账状态为已完成。
聚合 Usage：input 879 / output 134 / total 1013
```

会话详情中已确认存在 `tool_call`、`tool_result` 和最终 `text` 消息，三组调用与结果的 `call_id` 一一对应。

## 9. 当前边界

- 三个业务工具仍是确定性模拟数据，尚未接真实订单系统。
- 用户身份仍是开发环境 `X-User-ID`，生产环境必须接正式认证。
- 工具 Registry 是单进程内静态注册，不支持运行时远程上传代码。
- 工具超时只能停止异步等待；同步 Handler 若执行阻塞代码，仍应改为异步 I/O 或隔离到线程/任务系统。
- 调用次数与轮次限制是单请求内限制，尚未实现跨进程配额或分布式限流。
- 工具接口当前是非流式；工具执行过程的 SSE 事件可在后续阶段单独设计。
- Phase 6 Structured Output 尚未实现。
