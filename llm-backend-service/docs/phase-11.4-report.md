# Phase 11.4：Memory Classification 实现报告

## 1. 本阶段实现内容

Phase 11.4 已实现 `MemoryClassifier`。它接收 Phase 11.3 产生的
`MemoryCandidate`，综合确定性规则、独立阈值、用户明确意图、上游审核结果和
敏感信息策略，输出不可变的 `ClassificationDecision`。

本阶段完成：

- 判断候选是否值得保存；
- 区分短期、长期、忽略和需要确认四种处置结果；
- 对模型建议的 Memory Type 和 Scope 做规则复核；
- 独立计算重要程度与置信度，不以单个 LLM 分数直接决定保存；
- 为短期 Memory 计算 TTL，并限制建议过期时间上限；
- 识别完全重复和纠正场景下的潜在冲突；
- 阻断凭据、身份证号和有效银行卡号；
- 对邮箱、手机号、医疗信息和家庭地址要求用户确认；
- 尊重 Extraction 的 `automatic_save_allowed` 上游门禁；
- 增加可配置阈值、TTL、策略一致性校验和中文代码注释。

本阶段只产生分类决策，不写 PostgreSQL、Redis 或向量索引，也没有进入
Phase 11.5。

## 2. 分类架构

```text
MemoryCandidate（Phase 11.3）
    |
    +-- Type / Scope 确定性规则复核
    +-- 重要性规则分 + 候选分
    +-- 独立置信度检查
    +-- 敏感信息策略
    +-- Extraction 自动保存门禁
    +-- 重复 / 潜在冲突检查
    +-- 短期 / 长期阈值和 TTL
    |
    v
ClassificationDecision（不可变，仅给出建议）
    |
    +-- ignore
    +-- short_term
    +-- long_term
    +-- confirmation_required
```

`MemoryClassifier` 是纯决策组件：不调用 LLM、不访问数据库、不写缓存。已有
Memory 摘要必须由内部调用方按当前用户权限过滤后传入，分类器只进行比较。

## 3. 代码变更清单

### 新增

- `app/memory/classification/__init__.py`：Classification 公共接口。
- `app/memory/classification/schemas.py`：处置类型、冲突类型和不可变决策模型。
- `app/memory/classification/policies.py`：阈值、TTL、敏感信息和策略校验。
- `app/memory/classification/classifier.py`：完整分类决策流程。
- `tests/unit/test_memory_classification.py`：分类规则与安全策略测试。
- `docs/phase-11.4-report.md`：本报告。

### 修改

- `app/core/config.py`：增加 Classification 独立阈值与 TTL 配置。
- `.env.example`：增加本地默认配置示例。
- `README.md`：增加 Phase 11.4 报告索引。

## 4. 核心决策规则

### 4.1 Type 和 Scope

- “偏好、喜欢、希望、默认”等稳定倾向识别为 `PREFERENCE`；
- “流程、步骤、每次先……再……”识别为 `PROCEDURAL`；
- “这次、本次、今天、临时、当前任务”识别为 `EPISODIC + SESSION`；
- “以后、一直、长期、默认、每次”或明确“请记住”倾向 `USER` Scope；
- Type/Scope 是规则复核结果，不直接信任 LLM 建议。

### 4.2 重要性与置信度

两项指标完全独立：

- 重要性衡量候选是否有跨轮次复用价值。它综合候选分数、Memory Type、Scope、
  明确记忆意图和纠正意图；
- 置信度衡量提取结果是否可靠。明确记忆意图不会抬高置信度；带“不确定”标记的
  候选置信度最高限制为 `0.49`。

默认长期门槛为重要性 `0.60`、置信度 `0.80`；默认短期门槛为重要性
`0.30`、置信度 `0.50`。两项必须同时达到才能自动保存。

### 4.3 保存处置

- 一次性查询请求默认 `ignore`；
- Session 候选达到短期双阈值后为 `short_term`；
- User 候选达到长期双阈值后为 `long_term`；
- 用户明确要求记忆但置信度不足时为 `confirmation_required`；
- 没有明确记忆意图且低价值或低置信度时为 `ignore`；
- `should_save=true` 只允许出现在短期或长期处置中。

### 4.4 TTL 与过期时间

短期 Memory 默认 TTL 为 1,800 秒，最大 86,400 秒。候选建议的未来过期时间
可以缩短或替代默认 TTL，但不能突破最大 TTL；已过期建议退回默认 TTL。

长期 Memory 可以携带合法的未来过期时间。所有时间必须带时区。

### 4.5 安全与确认

- 明显凭据、18 位身份证号、通过 Luhn 校验的银行卡号：直接阻断；
- 邮箱、手机号、医疗信息、家庭地址：不得自动保存，必须确认；
- 用户明确要求保存也不能绕过安全策略；
- Extraction 已标记 `automatic_save_allowed=false` 时，Classification 不会重新放行；
- 决策只记录敏感类别，不复制命中的敏感原文到原因字段。

### 4.6 重复与冲突

- 同 Type、同 Scope 且规范化正文完全一致：`duplicate`，忽略保存；
- 纠正候选遇到同 Type、同 Scope 的已有 Memory：`potential`，要求确认；
- 本阶段不执行覆盖、合并或删除，避免 Classification 越权承担 Storage 职责。

## 5. 配置

```dotenv
MEMORY_CLASSIFICATION_LONG_TERM_IMPORTANCE_THRESHOLD=0.60
MEMORY_CLASSIFICATION_LONG_TERM_CONFIDENCE_THRESHOLD=0.80
MEMORY_CLASSIFICATION_SHORT_TERM_IMPORTANCE_THRESHOLD=0.30
MEMORY_CLASSIFICATION_SHORT_TERM_CONFIDENCE_THRESHOLD=0.50
MEMORY_CLASSIFICATION_SHORT_TERM_TTL_SECONDS=1800
MEMORY_CLASSIFICATION_MAX_SHORT_TERM_TTL_SECONDS=86400
```

策略模型会拒绝以下无效组合：

- 默认短期 TTL 大于最大短期 TTL；
- 短期重要性阈值高于长期重要性阈值；
- 短期置信度阈值高于长期置信度阈值。

## 6. 数据库和模型调用

- 数据库变更：无；
- Alembic 迁移：无；
- Redis 变更：无；
- LLM/Ollama 调用：无。

Classification 是确定性策略层，因此本阶段不需要用真实 Qwen 验收。真实 Qwen
负责 Phase 11.3 的候选提取，分类器负责对其结果再次审核。

## 7. 测试结果

### 7.1 定向测试

Classification 新增 24 个测试用例，连同 Extraction 回归共 38 项：

```bash
.venv/bin/pytest \
  tests/unit/test_memory_classification.py \
  tests/unit/test_memory_extraction.py -q
```

结果：

```text
38 passed
```

覆盖长期偏好、一次性请求、短期任务、独立分数、低置信度确认、上游门禁、
敏感信息、重复、纠正冲突、流程重分类、TTL 上限、策略配置、批量确定性、
无时区拒绝和决策一致性。

### 7.2 全量回归

```bash
PYTHONPYCACHEPREFIX=/tmp/llm-backend-phase114-pycache \
python3 -m compileall -q app scripts tests migrations

.venv/bin/pytest
```

真实结果：

```text
283 passed in 2.28s
```

## 8. 当前边界与风险

1. 当前重复检查是规范化正文精确匹配，不是向量语义去重。
2. 潜在冲突采用“纠正意图 + 同 Type/Scope”保守识别，尚未做字段级事实冲突分析。
3. 中文/英文模式是可审计的最小规则集，生产语料扩展应通过新增回归样例完成。
4. 敏感信息规则是保存前安全门禁，不替代完整的数据分类、加密和审计体系。
5. 分类器不自行查询已有 Memory；未来调用方必须先完成用户隔离。
6. `confirmation_required` 只表达决策，用户确认交互和持久化属于后续阶段。

## 9. 阶段验收

- [x] 实现 `MemoryClassifier`。
- [x] 判断是否保存及短期/长期处置。
- [x] 复核 Memory Type 和 Scope。
- [x] 独立评估重要性和置信度。
- [x] 实现用户确认决策。
- [x] 实现短期 TTL 与过期时间规则。
- [x] 实现重复和潜在冲突识别。
- [x] 实现敏感信息门禁。
- [x] 实现可配置 Memory Policy。
- [x] 编译、定向测试和全量回归通过。
- [x] 未写入数据库，未进入 Phase 11.5。

Phase 11.4 已完成，等待确认后再进入 Phase 11.5。
