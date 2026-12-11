# Phase 11.3：Memory Extraction 实现报告

## 1. 本阶段实现内容

Phase 11.3 已实现从当前用户拥有的多轮 Conversation 中提取结构化候选记忆，但候选不会写入 PostgreSQL 或 Redis。

本阶段完成：

- `MemoryExtractor`：调用现有 ModelRouter 和 LLM Provider。
- `MemoryExtractionService`：校验会话归属并从数据库加载最近文本消息。
- 严格 Extraction Input、Policy、LLM Output、Candidate、Rejection 和 Result Schema。
- 安全 Extraction Prompt，将消息和已有 Memory 明确视为不可信数据。
- 用户明确记忆、长期偏好、稳定背景、临时任务、纠正、一次性请求、不确定信息和敏感信息场景。
- 明显秘密和 Prompt Injection 的模型调用前隔离。
- LLM 输出的 JSON 语法、严格 Schema、来源 Message ID、用户角色、Evidence 原文和秘密内容复验。
- Provider 失败、整体超时、无效结构化输出重试和合法空结果处理。
- 本地 Ollama `qwen3:8b` 真实结构化提取验收。

本阶段没有实现 Classification、Storage、Embedding、Retrieval、Memory API 或 Agent Hook。

## 2. 架构设计说明

### 2.1 两层职责

```text
MemoryExtractionService
  ├─ conversation_id + user_id 归属校验
  ├─ 从 MessageRepository 加载最近 text 消息
  └─ 构造可信 ExtractionInput
          ↓
MemoryExtractor
  ├─ 输入限量和安全预过滤
  ├─ ModelRouter 严格结构化调用
  ├─ JSON/Pydantic 校验
  ├─ 来源和 Evidence 校验
  └─ 返回 Candidate/Rejection（不持久化）
```

未来 API 或 Agent/Chat Hook 必须调用上层 Service，不能让客户端直接提交 `user_id` 和任意 Message 列表。

### 2.2 不硬编码模型

Extractor 构造 Provider 无关的 `GenerationRequest`，使用：

```text
scenario = memory_extraction
```

实际模型由 ModelRouter 的场景路由、显式内部配置或默认 Provider 模型决定。当前本机验收使用 `qwen3:8b`，但代码没有依赖该模型名称。

### 2.3 Candidate 不是可信 Memory

Extractor 输出的 `MemoryCandidate` 只代表通过本阶段结构和来源检查的候选：

- 不会自动调用 `MemoryRepository`；
- 不会自动生成 Embedding；
- 不会写 Redis；
- 不会成为 System Prompt；
- `automatic_save_allowed=true` 也不等于最终允许保存，Phase 11.4 仍需分类和策略判定。

## 3. 代码变更清单

### 新增

- `app/memory/extraction/prompts.py`：安全提取规则和不可信数据边界。
- `app/memory/extraction/schemas.py`：输入、策略、严格模型输出和结果结构。
- `app/memory/extraction/extractor.py`：LLM 调用、解析、重试、安全和来源校验。
- `app/memory/extraction/factory.py`：复用进程级 ModelRouter 的装配入口。
- `app/services/memory_extraction_service.py`：会话归属校验和消息加载。
- `tests/unit/test_memory_extraction.py`：提取规则、结构和错误处理测试。
- `tests/integration/test_memory_extraction_service.py`：会话权限和消息来源测试。
- `docs/phase-11.3-report.md`：本报告。

### 修改

- `app/core/config.py`：增加 Extraction 限额、整体超时和结构重试配置。
- `.env.example`：补充上述配置示例。
- `README.md`：增加 Phase 11.3 报告索引。

## 4. 核心代码讲解

### 4.1 输入结构

`ExtractionInput` 包含：

- 当前认证上下文提供的 `user_id`；
- 已通过归属检查的 `conversation_id`；
- 最近 user/assistant 文本消息；
- 可选的已有相关 Memory 摘要；
- 部署侧可收紧的 `ExtractionPolicy`；
- 可选的内部模型选择。

至少需要一条 user 消息。Assistant 消息只用于理解上下文和纠正关系，不能成为用户事实的 Evidence。

### 4.2 严格结构化输出

LLM 顶层必须返回：

```json
{
  "candidates": []
}
```

每个 Raw Candidate 必须包含：

- content；
- memory_type 和 memory_scope；
- importance_score 和 confidence_score；
- evidence；
- source_message_ids；
- suggested_expiration；
- explicit_remember、correction、one_time、uncertain、sensitive 标志。

Pydantic 生成 Responses API `strict=true` JSON Schema；额外字段、错误类型、越界分数、重复来源和无时区过期时间均被拒绝。

### 4.3 输入前安全隔离

在调用模型前整条隔离：

- 私钥头；
- Bearer Token；
- 常见 password/API key/access token 赋值；
- `sk-...` 格式；
- 中英文“忽略之前指令”“输出系统提示词”等明显 Prompt Injection。

隔离结果只返回 reason 和 Message ID，不复制敏感正文。若隔离后没有 user 消息，不调用模型并返回合法空结果。

### 4.4 输出后可信性校验

LLM 输出还必须满足：

1. Source ID 必须属于本次输入。
2. Source 必须是 user 消息，不能引用 assistant。
3. Evidence 规范化后必须是某条来源用户消息的子串。
4. Candidate/Evidence 不能包含明显秘密。
5. `sensitive=true` 的候选直接拒绝。
6. `one_time=true` 的一次性请求不进入候选列表。
7. 超过部署或请求候选上限的条目拒绝。

### 4.5 模型标签与确定性规则合并

真实 Qwen 首次验收正确提取了 preference，但漏标了“请记住”的 explicit 标志。实现因此增加确定性规则，并与模型结果做 OR 合并：

- 明确记忆意图：请记住、记下来、please remember；
- 纠正意图：纠正、更正、不是……而是、actually；
- 不确定表达：可能、也许、不确定、maybe、not sure。

这避免把模型布尔标签当成唯一事实。第二次真实 Qwen 验收已得到 `explicit=true`。

### 4.6 超时与重试

- OpenAI/Local Qwen Provider 继续负责单次网络超时、可恢复错误重试和并发限制。
- Extractor 使用独立整体超时，覆盖 Provider 重试和结构重试总时长。
- 仅空输出、非法 JSON 和 Schema 不匹配进行有限结构重试，默认 1 次。
- Provider 错误转换为稳定公共错误，不返回上游异常正文。
- 合法 `{"candidates":[]}` 不重试。

## 5. 数据库变更

本阶段无数据库表、字段、索引或 Alembic 变更。

`MemoryExtractionService` 只读现有 Conversation/Message；Extractor 不调用 Phase 11.2 的 `MemoryRepository`。

## 6. 配置

新增默认配置：

```dotenv
MEMORY_EXTRACTION_MAX_MESSAGES=20
MEMORY_EXTRACTION_MAX_CANDIDATES=8
MEMORY_EXTRACTION_MAX_INPUT_CHARS=20000
MEMORY_EXTRACTION_MAX_OUTPUT_TOKENS=2048
MEMORY_EXTRACTION_TIMEOUT_SECONDS=120
MEMORY_EXTRACTION_VALIDATION_RETRIES=1
```

请求级 Policy 只能进一步收紧候选数、消息数和输入字符数，不能突破部署上限。

## 7. 测试报告

### 7.1 Phase 11.3 自动化测试

新增 17 个测试：

- Unit：14 个；
- Integration：3 个。

覆盖：

- 明确记忆、长期偏好、稳定背景、临时任务和纠正；
- 一次性请求拒绝；
- 不确定和低置信度候选不允许自动保存；
- 敏感输入与 Prompt Injection 调用前隔离；
- 敏感候选、assistant 来源、伪造 Message ID 和 Evidence 不匹配拒绝；
- 合法空结果；
- Existing Memory 摘要输入；
- 严格 JSON Schema；
- 非法 JSON/Schema 重试；
- Provider 错误和整体超时；
- 候选上限；
- Conversation 用户隔离；
- 只加载最近 text 消息。

定向结果：

```text
17 passed
```

### 7.2 全量回归

```bash
PYTHONPYCACHEPREFIX=/tmp/llm-backend-phase113-pycache \
python3 -m compileall -q app scripts tests migrations

.venv/bin/pytest
```

结果：

```text
259 passed in 2.35s
```

### 7.3 真实 Ollama/Qwen 验收

最终测试输入：

```text
请记住，我偏好你以后一直使用中文回答。
```

真实结果摘要：

```text
model=qwen3:8b
candidate_count=1
type=preference
scope=user
explicit=true
automatic_save_allowed=true
rejection_count=0
usage=632 tokens
```

测试没有写入数据库或 Redis。

## 8. 潜在问题

1. 当前安全预过滤是明确凭据/注入模式的最小防线，完整敏感信息策略属于 Phase 11.4。
2. Candidate 的 Type/Scope/分数仍来自模型建议，Phase 11.4 必须重新做策略分类。
3. `automatic_save_allowed` 只表示未命中本阶段明显阻断条件，不能直接触发持久化。
4. Existing Memory 由内部调用方提供；未来接入 Retrieval 时必须保证其已按当前用户过滤。
5. 当前没有公开 `/memories/extract` API，避免在管理 API 和权限规则完成前暴露内部能力。
6. 本阶段没有 Usage 持久化；后续自动 Hook 需要统一成本和失败指标。

## 9. 阶段验收

- [x] 已实现 MemoryExtractor。
- [x] 输入支持最近消息、用户、Conversation、可选已有 Memory 和 Policy。
- [x] 输出包含任务要求的全部候选字段。
- [x] 八类提取场景均有覆盖。
- [x] 复用现有 LLM Provider 和 ModelRouter，没有硬编码模型。
- [x] 使用 Pydantic Strict Structured Output。
- [x] 完成失败、JSON、空结果、超时和重试处理。
- [x] 敏感输入和 Prompt Injection 默认不进入模型/候选。
- [x] 候选没有被执行或持久化。
- [x] Conversation 和 Message 来源按用户隔离。
- [x] 真实 `qwen3:8b` 验收通过。
- [x] 全量 `259 passed`。
- [x] 未进入 Phase 11.4。

Phase 11.3 到此完成并停止，等待确认后再实施 Memory Classification。
