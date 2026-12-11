# Phase 6 完成报告：Structured Outputs

## 1. 阶段结论

Phase 6 已完成，并通过本机 Ollama `qwen3:8b`、Docker API 和 PostgreSQL 做了端到端验收。本阶段没有进入 Phase 7 工程化。

新增能力：

- `OrderAnalysis` Pydantic 业务模型。
- 从 Pydantic 自动生成严格 JSON Schema。
- Responses API `text.format` Structured Outputs。
- JSON 解析与 Pydantic strict 二次校验。
- 空输出、非法 JSON、Schema 不匹配、模型拒绝和不完整响应处理。
- 独立的 `StructuredOutputService` 和 `POST /api/v1/chat/structured`。
- `structured_input`、`structured` 消息持久化和 Token Usage 记账。

## 2. 协议依据

实现遵循 OpenAI 官方 [Structured Outputs 指南](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses)：Responses API 使用 `text.format` 传递 `json_schema`；`strict: true` 用于要求 Schema 遵从；对象需要 `additionalProperties: false`；调用方仍需处理拒绝和因 Token 上限等原因产生的不完整响应。

本项目发送的核心配置为：

```json
{
  "text": {
    "format": {
      "type": "json_schema",
      "name": "order_analysis",
      "schema": {},
      "strict": true
    }
  }
}
```

Structured Outputs 用于约束模型对用户的最终响应；Function Calling 用于连接后端工具。两个模块保持独立。

## 3. OrderAnalysis

第一版固定结构：

| 字段 | 类型 | 约束 |
|---|---|---|
| `order_count` | integer | 非负 |
| `total_amount` | number | 非负 |
| `risk_level` | enum | `low / medium / high` |
| `analysis` | string | 非空说明 |

所有字段必填，额外字段禁止。JSON Schema 由 Pydantic Model 自动生成，避免手写 Schema 与 Python 类型长期漂移。

## 4. 双重校验与错误边界

```text
用户输入
  → Provider 严格 JSON Schema
  → 模型输出 JSON 文本
  → JSON 语法解析
  → Pydantic strict 业务校验
  → 保存结构化消息和 Usage
```

公共错误：

- `STRUCTURED_OUTPUT_EMPTY`
- `STRUCTURED_OUTPUT_INVALID_JSON`
- `STRUCTURED_OUTPUT_VALIDATION_ERROR`
- Provider 拒绝：`PROVIDER_REFUSAL`
- Provider 不完整响应：`PROVIDER_INCOMPLETE_RESPONSE`

错误日志只记录安全错误码，不保存可能包含敏感内容的非法原始输出。

## 5. 与普通聊天的隔离

结构化生成没有复用普通聊天的自由文本成功持久化逻辑。消息保存为：

```text
user / structured_input
assistant / structured
```

Repository 和 ContextService 只选择 `message_type=text` 作为普通聊天历史，因此结构化输入和 JSON 输出不会被错误拼进普通对话上下文。

## 6. 自动化测试

执行结果：

```text
57 passed
应用总体覆盖率：91%
```

覆盖范围：

- `text.format` 参数位置及 `strict` 配置。
- Pydantic Schema 必填字段、枚举和 `additionalProperties: false`。
- 正确 JSON 解析、数字字符串拒绝、非法枚举和额外字段拒绝。
- 空输出、非法 JSON、业务校验失败及失败日志。
- Provider 拒绝和用户会话隔离。
- 结构化消息、Usage 持久化和 API 集成。
- 所有自动化测试使用 Stub/Fake，不依赖真实 OpenAI Key。

## 7. Ollama 与 Docker 实机验收

2026-11-13 实测：

- Ollama：`0.40.14`
- 模型：`qwen3:8b`
- API、PostgreSQL、Redis：全部 healthy
- `alembic check`：无待生成迁移
- Ollama `/v1/responses`：接受 `text.format` 严格 JSON Schema

真实请求输入包含：80 笔订单、总金额 12000.5 元、15 笔重复支付重试。实际结果：

```json
{
  "order_count": 80,
  "total_amount": 12000.5,
  "risk_level": "medium",
  "analysis": "重复支付重试比例为 18.75%，建议检查支付流程并排查异常行为。"
}
```

实际 Usage：input 96、output 114、total 210。PostgreSQL 会话详情已确认保存一条 `structured_input` 和一条 `structured` 消息。

## 8. 当前边界

- 第一版只支持固定的 `OrderAnalysis`，尚未开放客户端任意上传 JSON Schema。
- Schema 保证数据形状和类型，不能保证模型分析结论在业务语义上绝对正确。
- `total_amount` 当前使用 JSON number/Python float；真实财务结算仍应在业务层使用 Decimal 或最小货币单位。
- 结构化接口当前是非流式；字段级流式解析尚未实现。
- 正式认证、分布式限流和监控属于 Phase 7。
