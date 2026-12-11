# Phase 3 完成报告

## 完成内容

- `LLMProvider` 抽象接口，业务层不依赖 OpenAI SDK 类型。
- OpenAI Python SDK 2.54.0 + Responses API 异步适配器。
- 非流式生成与 `response.output_text`、Usage、request ID 映射。
- 基于语义事件的流式生成：created、output text delta、completed、error/failed/incomplete。
- 流取消透传和流资源关闭，避免客户端断开后遗留上游连接。
- 认证、权限、校验、限流、超时、连接、上游不可用和响应状态错误归一化。
- 仅对可重试错误执行指数退避与抖动，SDK 内建重试关闭，避免双重重试。
- `asyncio.Semaphore` 进程内模型调用并发限制。
- 场景路由、显式模型选择和仅针对可重试错误的可选降级模型。
- Provider-neutral Token Usage 与可插拔持久化/成本计算接口。
- 为 Phase 5 预留并实际解析 Responses Function Call 的 `call_id/name/arguments`，但本阶段不执行工具。

## 核心技术原理

Provider 层把第三方 SDK 对象翻译为稳定的领域对象。这样 Chat Service、Tool Service 和测试只依赖 `GenerationRequest`、`LLMResponse`、`StreamEvent`，将来接入 Qwen、DeepSeek 或其他 OpenAI 兼容服务时不会污染业务层。

流式响应不是简单字符串迭代，而是处理有类型的生命周期事件。只有 `response.output_text.delta` 被视为文本增量，`response.completed` 提供最终 Response 和 Usage；failed、incomplete、refusal 保留各自语义。客户端取消使用 `CancelledError` 原样传播，不能被包装成普通 Provider 错误。

重试由 Provider 统一控制：限流、超时、连接错误、408/409/429/5xx 可重试，认证、权限和错误请求不可重试。流建立后不会从头自动重放，避免前端收到重复增量。

Token 统计只信任 API 返回的 Usage。成本计算是可插拔策略，因为模型价格不同且会变化；本阶段不硬编码价格表。

## 官方接口依据

- [Responses API Reference](https://developers.openai.com/api/reference/resources/responses)
- [Streaming API responses](https://developers.openai.com/api/docs/guides/streaming-responses)

官方文档确认流式请求使用 `stream=True`，常见文本事件为 `response.created`、`response.output_text.delta`、`response.completed` 和 `error`；Response Usage 提供 input、output 和 total tokens。

## 可选方案

- 可以直接在 Service 层使用 OpenAI SDK，但会造成 SDK 类型和异常向业务层扩散，未采用。
- 可以完全使用 SDK 内建重试；当前自管重试能保持所有 Provider 一致的错误分类、退避和指标语义。
- 可以用 `previous_response_id` 让 OpenAI 托管会话状态；本项目要求 PostgreSQL 持久化并自主管理上下文，因此 Phase 4 将显式组装历史。
- 可以对流式请求中途失败自动降级；这会产生重复或拼接错误的输出，因此只对尚未产生内容的非流式请求做模型降级。

## 实际测试结果

- 宿主机与 API 镜像均为 Python 3.12.12；Docker 基础镜像固定为 `python:3.12.12-slim`。
- OpenAI SDK 2.54.0，已通过运行时签名检查确认 `AsyncResponses.create` 支持当前参数。
- pytest：22/22 通过，不访问真实 OpenAI API。
- 总覆盖率：88%；OpenAI Provider 覆盖率：83%。
- 覆盖普通响应、Usage、Function Call 解析、重试/不重试、缺少 API Key、不完整、拒绝、流式事件、流失败、取消清理、路由降级和 Token Manager。
- `docker compose up --build -d --wait` 成功；API、PostgreSQL、Redis 均健康。
- 就绪接口返回 HTTP 200，数据库与 Redis 检查均为 `ok`；`alembic check` 未发现待生成迁移。

## 当前已知边界

- 尚未暴露聊天 API；Phase 4 由 Chat Service 调用 Router/Provider。
- 未配置真实 `OPENAI_API_KEY`，因此没有执行产生费用的线上模型调用；Mock 测试验证协议和异常分支。
- Structured Output 在 Phase 6 实现；本阶段类型已保留扩展空间。
- 并发限制当前是单进程级，跨实例配额和 Redis 限流属于 Phase 7。
