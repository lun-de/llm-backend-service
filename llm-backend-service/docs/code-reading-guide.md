# LLM Backend Service 中文代码阅读指南

这份文档解决三个问题：

1. 项目为什么要拆成这些目录？
2. 一次 HTTP 请求到底经过了哪些对象？
3. 第一次阅读时应该按什么顺序看，才不会在文件之间迷路？

## 1. 先记住一条主线

这个项目最重要的依赖方向是：

```text
HTTP 请求
   ↓
API Controller（协议层）
   ↓
Service（业务编排层）
   ├── ContextService（上下文规则）
   ├── Repository（数据库访问）
   └── ModelRouter（模型选择）
           ↓
       LLMProvider（模型厂商适配）
           ↓
       Ollama Qwen / OpenAI Responses API
```

只允许上层调用下层。Repository 不应该调用 API，Provider 也不应该读取 Conversation 表。
这种单向依赖让每层都能独立测试，也让未来替换模型、数据库或认证方式时不必重写全部代码。

可以把各层理解成餐厅：

- API 是服务员：接收客人的请求，并按统一格式返回结果。
- Service 是店长：知道完成业务需要协调哪些步骤，以及事务在哪里提交。
- Repository 是仓库管理员：只负责准确地取出或保存数据。
- ContextService 是配餐规则：决定哪些历史消息能够放进本次模型上下文。
- ModelRouter 是调度员：决定这次使用哪个模型。
- Provider 是翻译员：把内部统一请求翻译成 OpenAI SDK 能理解的格式。

## 2. 目录全景和每个模块的职责

```text
app/
├── main.py                    # 应用装配入口
├── api/                       # HTTP 协议层
│   ├── response.py            # 统一成功响应
│   └── v1/
│       ├── health.py          # 健康检查接口
│       ├── conversation.py    # 会话 CRUD 接口
│       ├── chat.py            # 普通、SSE、工具和结构化聊天接口
│       └── tools.py           # 当前用户可用工具目录
├── core/                      # 跨业务的基础能力
│   ├── config.py              # 环境变量配置
│   ├── exceptions.py          # 统一异常响应
│   ├── logging.py             # JSON 日志和脱敏
│   ├── middleware.py          # request_id 和访问日志
│   ├── request_context.py     # 异步请求上下文
│   └── security.py            # 当前开发身份入口
├── db/                        # 数据基础设施
│   ├── base.py                # ORM Base 和公共时间字段
│   ├── session.py             # PostgreSQL Engine/Session
│   └── redis.py               # Redis 客户端
├── models/                    # 数据库表的 ORM 映射
│   ├── conversation.py
│   ├── message.py
│   └── llm_request_log.py
├── schemas/                   # HTTP 请求/响应的数据契约
│   ├── conversation.py
│   ├── chat.py
│   └── structured.py          # OrderAnalysis 严格业务模型
├── repositories/              # SQLAlchemy 查询封装
│   ├── conversation_repository.py
│   ├── message_repository.py
│   └── llm_log_repository.py
├── services/                  # 业务规则和流程编排
│   ├── conversation_service.py
│   ├── context_service.py
│   ├── chat_service.py
│   ├── tool_service.py         # Function Calling 循环
│   ├── structured_output_service.py # 结构化输出解析与校验
│   └── health.py
├── llm/                       # 与模型厂商隔离的接入层
│   ├── types.py               # 稳定领域类型
│   ├── base.py                # Provider 抽象接口
│   ├── exceptions.py          # 模型错误分类
│   ├── openai_provider.py     # OpenAI Responses API 适配
│   ├── local_qwen_provider.py # Ollama Qwen 适配
│   ├── model_router.py        # 模型选择和降级
│   ├── token_manager.py       # Token 记账
│   └── factory.py             # Provider/Router 对象装配
└── tools/                     # 后端受控工具系统
    ├── registry.py            # 注册、注销、查询和 Schema
    ├── executor.py            # 校验、权限、超时和并发执行
    ├── types.py               # 工具定义、上下文和结果类型
    ├── factory.py             # 内建工具装配
    └── business/order_tools.py # 三个模拟订单工具
```

### `app/main.py`：应用装配入口

这里不写业务逻辑，只负责把应用零件装起来：

- 创建 FastAPI。
- 注册 CORS 和 request_id 中间件。
- 注册统一异常处理器。
- 挂载 health、conversation、chat、tools 路由。
- 在进程退出时关闭 PostgreSQL 与 Redis 连接。

阅读时重点看 `create_app()`。全局 `app = create_app()` 只是 Uvicorn 的默认入口；测试可以自己调用
`create_app(test_settings)`，因此不会被真实环境配置绑死。

### `app/api/`：HTTP 协议层

API 层只做四件事：

1. 用 Pydantic 接收和校验参数。
2. 用 FastAPI `Depends` 注入用户、数据库 Session 和 Service。
3. 调用 Service。
4. 把返回值编码成 JSON 或 SSE。

它不直接写 SQL，也不直接调用 OpenAI。否则权限、事务和错误处理会散落在每个接口里。

`response.py` 把所有成功响应包装成：

```json
{
  "request_id": "...",
  "data": {},
  "meta": {}
}
```

### `app/core/`：所有模块共享的基础能力

- `config.py`：唯一允许集中声明环境配置的地方。业务模块依赖 `Settings`，不自行读取环境变量。
- `request_context.py`：使用 `ContextVar` 保存 request_id。它能在 asyncio 并发环境中隔离不同请求。
- `middleware.py`：读取或生成 request_id，统计 HTTP 耗时，并写入结构化访问日志。
- `logging.py`：输出 JSON 日志；遇到 password、token、api_key 等字段时递归脱敏。
- `exceptions.py`：把业务错误、参数错误和未知异常转换成统一错误响应。
- `security.py`：当前使用开发环境 `X-User-ID`。生产环境明确拒绝这种身份方式，避免误当成正式认证。

### `app/db/`：连接如何建立和释放

`session.py` 中的 Engine 是进程级连接池，`AsyncSession` 是请求级工作单元。

```text
应用进程
└── 一个 Engine / 连接池
    ├── 请求 A 的 AsyncSession
    ├── 请求 B 的 AsyncSession
    └── 请求 C 的 AsyncSession
```

`get_db_session()` 是 FastAPI 依赖。接口执行异常时会回滚 Session；真正的业务提交时机由 Service 决定。

### `app/models/`：数据库表长什么样

ORM Model 描述数据库结构，不负责 API 参数校验。

- `Conversation`：会话所有者、标题、创建时间、更新时间。
- `Message`：角色、JSON 内容、消息类型、Token 数量。JSON 内容为工具调用结果等未来类型保留空间。
- `LLMRequestLog`：每次模型调用的模型、Token、耗时、成功/失败状态。

`Conversation.messages` 使用级联删除：删除会话时，其消息自动删除。`llm_request_log` 的会话外键则是
`SET NULL`，因此即使会话被删除，使用量审计仍然可以保留。

### `app/schemas/`：API 数据长什么样

Schema 和 Model 容易混淆：

| 类型 | 用途 | 示例 |
|---|---|---|
| ORM Model | 数据库表映射 | `Message` |
| Pydantic Schema | HTTP 输入输出校验 | `ChatRequest` |
| LLM Domain Type | Provider 与 Service 的稳定契约 | `GenerationRequest` |

三者故意分开。数据库字段发生变化时，不一定要改变公共 API；OpenAI SDK 类型变化时，也不应该污染数据库模型。

### `app/repositories/`：所有 SQL 从这里进入

Repository 只负责“怎么查、怎么写”，不负责“当前用户是否应该看到 404”之类的业务决策。

- `ConversationRepository`：创建、按用户查询、分页、删除、刷新更新时间。
- `MessageRepository`：创建消息、读取完整历史、限量读取最近消息、统计消息数量。
- `LLMLogRepository`：写入成功 Usage 和失败摘要，同时作为 TokenManager 的 Sink。

Repository 通常只 `flush()`，不随意 `commit()`。Service 才知道哪些写操作必须放在同一个事务里。

### `app/services/`：真正的业务逻辑

#### `ConversationService`

负责：

- 创建和提交会话。
- 查询列表和详情。
- 校验会话是否属于当前用户。
- 删除会话。

`require_owned()` 对“会话不存在”和“会话属于别人”都返回 404，这是为了避免通过响应差异枚举别人的会话 ID。

#### `ContextService`

它只处理短期 Conversation History，不处理长期 Agent Memory。

算法是：

1. 先计算 System Prompt 和当前用户消息所需预算；它们不能被截断。
2. 把历史组合成完整轮次：一个 user 消息加后续 assistant 消息。
3. 从最近一轮开始向前装入。
4. 某一整轮放不下时停止，不跳过它去选更旧历史。
5. 输出最终模型 input、估算 Token 数和被截断消息数。

默认估算器不绑定具体模型，只用于调用前保护。真正记账始终相信 Provider 返回的 Usage。

#### `ChatService`

这是 Phase 4 的核心编排器。它把所有零件连接起来，但自身不写 SQL，也不理解 OpenAI SDK 对象。

非流式 `send()` 流程：

```text
校验会话所有权
  → 查询最近历史
  → ContextService 组装上下文
  → 保存并提交用户消息
  → ModelRouter.generate()
  → 保存助手消息
  → TokenManager 写 Usage
  → 同一事务提交助手消息和 Usage
```

为什么用户消息先单独提交？因为模型超时不代表用户没有发送过消息。保留用户消息便于审计和重试；失败时不会伪造助手消息。

流式 `stream()` 流程基本相同，区别是 Provider 增量先转换成 Service 事件：

```text
message_start → content_delta × N → message_end
                                  ↘ error
```

只有收到 Provider 的 completed 事件后才保存完整助手消息。客户端断开会触发 `CancelledError`，这个异常不能包装成普通错误，必须继续传播，让 Provider 关闭上游 HTTP 流。

### `app/llm/`：为什么还要多一层 Provider

如果 ChatService 直接使用 `AsyncOpenAI`，将来换 Qwen 或 DeepSeek 时，SDK 类型、异常和流事件会侵入整个业务层。

因此这里定义了稳定边界：

- `types.py`：`GenerationRequest`、`LLMResponse`、`StreamEvent`、`TokenUsage`。
- `base.py`：Provider 只需要实现 `generate()` 和 `stream()`。
- `openai_provider.py`：负责把这些稳定类型和 OpenAI Responses API 相互转换。
- `exceptions.py`：把 SDK 异常归一化，并明确哪些错误可重试。
- `model_router.py`：根据显式模型、业务场景或默认配置选择模型。
- `token_manager.py`：使用官方 Usage 记录 Token，价格策略可独立替换。
- `factory.py`：缓存 Provider 和 Router，保证并发信号量、SDK Client 和连接池能够共享。

`OpenAIProvider` 的边界非常重要：它不查会话、不保存消息、不决定用户权限。

## 3. 一次普通聊天请求的完整调用链

请求：

```http
POST /api/v1/chat
X-User-ID: user-a
Content-Type: application/json

{
  "conversation_id": "...",
  "message": "你好"
}
```

调用链：

```text
RequestContextMiddleware
  生成 request_id
        ↓
api/v1/chat.py::chat
  Pydantic 校验 ChatRequest
  注入 user_id / AsyncSession / ChatService
        ↓
ChatService.send
        ↓
ConversationService.require_owned
  ConversationRepository.get_for_user
        ↓
MessageRepository.list_recent + count_for_conversation
        ↓
ContextService.build
        ↓
MessageRepository.create(user)
  commit 用户消息
        ↓
ModelRouter.generate
  选择 chat 场景模型
        ↓
OpenAIProvider.generate
  Responses API + 重试 + 并发限制
        ↓
LLMResponse
        ↓
MessageRepository.create(assistant)
TokenManager.record → LLMLogRepository.save
  commit 助手消息和 Usage
        ↓
ChatResponse → success envelope → HTTP JSON
```

排查问题时沿这条链从上往下找，不要一开始就在所有目录全局搜索。

## 4. 推荐阅读顺序

第一次不要按目录字母顺序读。建议分七轮：

### 第一轮：先看系统怎么启动

1. `app/main.py`
2. `app/core/config.py`
3. `app/db/session.py`

目标：知道应用、配置和数据库 Session 从哪里来。

### 第二轮：看一个最简单接口

1. `app/api/v1/health.py`
2. `app/services/health.py`
3. `app/api/response.py`

目标：理解 Controller → Service → 统一响应的最小链路。

### 第三轮：理解会话数据

1. `app/models/conversation.py`
2. `app/models/message.py`
3. `app/schemas/conversation.py`
4. `app/repositories/conversation_repository.py`
5. `app/repositories/message_repository.py`
6. `app/services/conversation_service.py`
7. `app/api/v1/conversation.py`

目标：分清 Model、Schema、Repository、Service。

### 第四轮：理解上下文算法

1. `app/services/context_service.py`
2. `tests/unit/test_context_service.py`

先看测试里的输入输出，再回来看实现，会比直接读算法容易很多。

### 第五轮：理解 LLM 隔离层

1. `app/llm/types.py`
2. `app/llm/base.py`
3. `app/llm/exceptions.py`
4. `app/llm/model_router.py`
5. `app/llm/openai_provider.py`
6. `tests/unit/test_openai_provider.py`

目标：理解为什么业务层永远不应该出现 OpenAI SDK Response 类型。

### 第六轮：读核心 ChatService

1. `app/services/chat_service.py`
2. `tests/unit/test_chat_service.py`
3. `app/api/v1/chat.py`
4. `tests/integration/test_chat_api.py`

此时前五轮的概念已经准备好，ChatService 就不再是一堆陌生依赖，而只是把它们按顺序组合起来。

### 第七轮：补齐工程能力

1. `app/core/middleware.py`
2. `app/core/request_context.py`
3. `app/core/logging.py`
4. `app/core/exceptions.py`
5. `app/core/security.py`

目标：理解 request_id、日志脱敏、异常安全和身份边界。

## 5. 用测试帮助阅读

建议边读边运行小范围测试：

```bash
# 只看上下文算法
.venv/bin/python -m pytest tests/unit/test_context_service.py -vv

# 只看 ChatService 编排
.venv/bin/python -m pytest tests/unit/test_chat_service.py -vv

# 看 HTTP + Service + Repository 的集成
.venv/bin/python -m pytest tests/integration/test_chat_api.py -vv

# 看 Function Calling 完整循环
.venv/bin/python -m pytest tests/unit/test_tool_service.py tests/integration/test_tool_api.py -vv

# 最后运行全部测试和覆盖率
.venv/bin/python -m pytest --cov=app
```

测试文件是“可执行的使用说明”。例如想知道 Token Budget 截断后的输入长什么样，直接看
`test_context_uses_recent_complete_turns`，通常比从实现反推更快。

## 6. 修改需求时应该改哪里

| 需求 | 首先修改 | 通常还要修改 |
|---|---|---|
| 新增会话字段 | Model + Alembic | Schema、Repository、测试 |
| 新增 HTTP 参数 | Schema | API、Service、测试 |
| 改上下文截断规则 | ContextService | Context 单测 |
| 更换 OpenAI 模型 | 环境配置 | 通常不改业务代码 |
| 接入新模型厂商 | 新 Provider | factory/router、Provider 测试 |
| 改错误响应格式 | core/exceptions | API 集成测试 |
| 接入正式登录系统 | core/security | main/dependencies、权限测试 |
| 新增工具调用 | tools + ToolService | Provider 请求类型、Phase 5 测试 |
| 新增结构化输出 | Pydantic Schema + StructuredOutputService | Provider text.format、解析测试 |

## 7. Phase 5 应该怎样读

先看 `app/tools/types.py`，理解四个核心对象：

- `ToolDefinition`：后端允许执行什么函数。
- `ToolContext`：后端自行注入的可信用户和会话信息，模型无权覆盖。
- `ToolCall`：模型提出的函数名、JSON 参数和 `call_id`。
- `ToolExecutionResult`：后端执行成功或失败后的稳定结果。

然后按下面顺序阅读：

```text
business/order_tools.py
  → registry.py
  → executor.py
  → services/tool_service.py
  → api/v1/chat.py 的 /chat/tool
```

`ToolService` 的循环是本阶段主线：

```text
模型收到工具 Schema
  → 返回一个或多个 function_call
  → Executor 并发执行后端函数
  → 用相同 call_id 生成 function_call_output
  → 把模型原始 output 和工具结果继续发给模型
  → 没有新工具调用时得到最终文本
```

数据库中的 `tool_call` 和 `tool_result` 是审计消息，不是普通对话文本。`ContextService` 和
`MessageRepository.list_recent_text()` 会明确排除它们；下一次普通聊天只带用户和助手的最终文本，
不会把结构化 JSON 错当成空字符串历史。

`LocalQwenProvider` 继承 `OpenAIProvider`，因为 Ollama 暴露的是兼容的 Responses 协议。它只改三件事：

1. SDK 的 `base_url` 指向 Ollama `/v1`。
2. 使用无敏感性的占位 API Key。
3. 给 Qwen3 发送 `reasoning.effort=none`，默认关闭 thinking。

这意味着解析普通文本、Usage、流事件和 `function_call` 的代码无需复制。

## 8. Phase 6 应该怎样读

阅读顺序：

```text
schemas/structured.py 的 OrderAnalysis
  → llm/types.py 的 GenerationRequest.text_format
  → openai_provider.py 的 text.format 参数转换
  → services/structured_output_service.py
  → api/v1/chat.py 的 /chat/structured
```

这里存在两层校验：

1. 请求模型时发送 `strict: true` JSON Schema，让模型按固定结构生成。
2. 收到文本后使用 `OrderAnalysis.model_validate_json(..., strict=True)` 再校验一次。

第二层不能省略，因为 Provider 兼容实现、拒绝、截断或异常输出都可能使结果不符合业务契约。解析错误被区分为：空输出、非法 JSON 和 Schema 校验失败；模型拒绝和不完整响应由 Provider 层先转换为标准错误。

结构化输入和输出分别保存为 `structured_input`、`structured`。它们用于审计，但不会进入普通聊天的文本历史，避免 JSON 对象破坏普通多轮对话。

Function Calling 与 Structured Outputs 不应混淆：前者用于让模型选择后端能力，后者用于约束模型最终响应的数据形状。

## 9. 当前阶段刻意没有做的事情

- 正式认证、分布式限流、监控：后续工程化阶段。
- RAG、Agent Loop、长期 Memory：未来阶段。

这些功能不是遗漏，而是为了让每一层在进入下一阶段前保持清楚、可测试。

## 10. 阅读时最容易混淆的概念

### Conversation History 和 Agent Memory

History 是当前会话里真实发生过的消息，用于最近 N 轮上下文；Memory 是跨会话提炼、检索和合并的长期信息。当前项目只实现 History。

### Token 估算和 Token Usage

- 估算：调用前决定历史能否放入预算，可以有误差。
- Usage：模型服务调用后返回的实际数量，用于记账和统计。

不能用估算值替代官方 Usage。

### `flush()` 和 `commit()`

- `flush()`：把当前变更发送给数据库，从而取得 ID，但事务尚未最终提交。
- `commit()`：事务真正完成，其他事务可以稳定看到结果。

Repository 使用 `flush()`，Service 决定何时 `commit()`，这就是事务边界属于业务层的原因。

### 普通错误和流式错误

普通接口尚未发送响应头时，可以返回 HTTP 4xx/5xx。SSE 一旦开始输出，HTTP 200 响应头已经发送，后续错误只能通过 `event: error` 告诉客户端。

## 11. 最小调试路线

遇到问题时按以下顺序检查：

1. 查看响应中的 `request_id`。
2. 用 request_id 搜索 JSON 日志。
3. 判断失败发生在参数校验、所有权、数据库、上下文还是 Provider。
4. Conversation 问题看 PostgreSQL 的 conversation/message。
5. 模型问题看 llm_request_log 的 status、model、latency 和标准化 error_message。
6. 工具问题看 tool_call/tool_result 的 call_id、error_code 和执行轮次。
7. 只在需要时进入 LocalQwenProvider/OpenAIProvider；不要把所有 500 都先归因于模型。

掌握“请求链路”和“依赖方向”后，这个项目虽然文件较多，但每个文件只承担一个相对稳定的职责。
