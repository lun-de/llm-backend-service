# Phase 4 完成报告

## 完成内容

- Conversation、Message、LLM Request Log 的异步 Repository。
- 创建、列表、详情和删除会话，并在所有读写路径执行用户级隔离。
- 普通 Chat API：持久化用户消息、组装上下文、调用 Model Router、持久化助手回复和 Usage。
- SSE Chat API：统一 `message_start`、`content_delta`、`message_end`、`error` 事件协议。
- 最近 N 轮完整对话选择、System Prompt 注入、输入 Token Budget 和历史截断。
- Token 估算器接口及默认 UTF-8 保守估算实现；API Usage 仍是实际统计的唯一依据。
- LLM 成功与失败日志；上游异常转换为安全的公共错误，不泄露内部信息。
- 开发环境 `X-User-ID` 身份依赖；生产环境显式禁用，避免测试 Header 被误用为认证。
- 消息创建时间使用应用端高精度 UTC，并保留数据库默认值，保证高频写入时的上下文顺序。

## 核心设计

API Controller 只负责协议转换，ConversationService 和 ChatService 承担业务编排，Repository 负责 SQLAlchemy 查询。Provider 类型不会进入 API 或数据库层。

上下文按“用户消息开始、后续助手回复结束”组成完整轮次，从最新轮次向前选择。遇到不能完整放入预算的轮次便停止，避免只发送半轮历史。System Prompt 使用 Responses API 的 `instructions`，历史与当前用户消息使用显式输入项。

用户消息在模型调用前提交。这样即使模型超时或上游不可用，用户输入仍是可审计的会话历史；失败日志单独提交，不会生成伪造的助手消息。成功时助手消息和 Token Usage 在同一事务中提交。

SSE 在响应头发出后无法再修改 HTTP 状态，因此流内错误使用独立 `error` 事件。客户端断开产生的取消异常原样传播，由 Provider 的 `finally` 关闭上游流，不保存不完整助手消息。

Conversation History 只服务当前多轮上下文，未与未来 Agent Memory 共用抽象或数据表。

## 方案取舍

- 未使用 OpenAI `previous_response_id` 托管历史，因为本项目要求 PostgreSQL 持久化、用户隔离和可控截断。
- 未引入 `tiktoken` 绑定特定模型。当前预算估算器可替换，实际 Token 统计只使用 Provider Usage；未来可按模型注入精确 tokenizer。
- 未在整个 LLM 网络调用期间持有数据库事务，以避免长事务占用连接和锁。
- 未把 `X-User-ID` 当作生产认证；生产模式会返回 `AUTH_NOT_CONFIGURED`。

## 测试结果

- Python：3.12.12。
- pytest：33/33 通过，未调用真实 OpenAI API。
- 总覆盖率：91%；ChatService 95%；ContextService 99%。
- 覆盖 Repository CRUD、用户隔离、多轮上下文、完整轮次截断、预算超限、普通聊天持久化、Token 日志、SSE 完成和错误事件、Provider 失败归一化。
- 测试数据库使用独立的异步 SQLite 内存实例；Docker 验收使用 PostgreSQL 17。
- Docker Compose 重建成功，API、PostgreSQL、Redis 均为 healthy；Python 3.12.12。
- PostgreSQL 实机验证通过：创建、列表、详情、跨用户 404 隔离、删除及级联清理。
- 未配置 API Key 时，Chat 返回安全的 HTTP 503/`PROVIDER_CONFIGURATION_ERROR`，保留用户消息、不生成助手消息，并记录失败请求。
- `alembic check` 未发现模型与迁移差异。

## 当前边界

- 尚未接入真实身份提供方；生产模式下 Chat/Conversation API 不可用，直到替换身份依赖。
- 默认 Token 估算用于调用前预算保护，不等同于模型官方 tokenizer 的精确计数。
- 同一会话的跨实例并发串行化和幂等键尚未实现，属于后续工程化范围。
- Function Calling、工具循环和 Structured Output 分别留在 Phase 5、Phase 6。
- 本机未配置真实 `OPENAI_API_KEY`，因此 Docker 验收不发送付费模型请求。
