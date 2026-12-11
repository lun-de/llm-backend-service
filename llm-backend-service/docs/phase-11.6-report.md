# Phase 11.6：Memory Retrieval 实现报告

## 1. 本阶段实现内容

Phase 11.6 已实现 `MemoryRetriever`，支持关键词、语义和混合检索，并在数据库
召回前强制应用用户、Scope、状态、过期时间和 Conversation 权限条件。

本阶段完成：

- PostgreSQL `tsvector` + 正文包含匹配的关键词检索；
- 本地 Qwen Query Embedding + pgvector cosine 语义检索；
- 两路候选按 `memory_id` 合并去重；
- 语义、关键词、重要性、置信度、时间衰减和使用情况的归一化排序；
- 可配置 Top-K、Oversampling、最低相关性阈值和排序权重；
- User Memory 与 Session Memory 的明确 Scope 过滤；
- Session Memory 强制校验 `conversation_id`；
- Active 状态和未过期条件；
- 检索结果访问次数和最后访问时间追踪；
- Hybrid 模式在真实 Embedding 不可用时明确降级为关键词检索；
- Semantic-only 模式不隐藏 Embedding 错误，也不使用 Mock 向量。

本阶段没有构建 Agent Memory Context，也没有进入 Phase 11.7。

## 2. 检索流程

```text
MemoryRetrievalQuery
        |
        +-- user_id（可信 Agent/认证上下文）
        +-- scopes / conversation_id
        +-- mode / top_k / minimum_relevance
        |
        v
Query Embedding（semantic / hybrid）
        |
        +-----------------------------+
        |                             |
        v                             v
PostgreSQL Keyword Recall       pgvector Semantic Recall
        |                             |
        +-- SQL 内权限过滤 ------------+
                      |
                      v
             memory_id 合并去重
                      |
                      v
             归一化多因素排序
                      |
                      v
        Minimum Relevance + Top-K
                      |
                      v
             更新访问计数并返回
```

## 3. 权限和数据范围

关键词和向量查询均在 SQL `WHERE` 阶段应用：

```text
user_id = 当前用户
status = active
expires_at IS NULL OR expires_at > now
memory_scope = user
OR
(memory_scope = session AND conversation_id = 当前 Conversation)
```

因此实现不会先跨用户召回，再在 Python 中过滤。

### tenant_id 说明

当前项目没有可信 tenant 身份、tenant 字段或租户成员关系，Phase 11.1 已明确 V1
只开放 User/Session Scope。为了避免伪安全，本阶段没有仅增加一个客户端可传的
`tenant_id` 并宣称完成租户隔离。

当前可靠安全边界是：

- 必须提供可信 `user_id`；
- 所有 SQL 强制按 `user_id` 过滤；
- Session 额外按 Conversation 过滤；
- 无权限和过期记录不进入应用候选集合。

未来引入可信 Tenant 身份时，需要同时修改认证上下文、数据表、迁移、唯一索引、
所有写入路径和全部检索 SQL，而不能只改 Retrieval Schema。

## 4. 三种检索模式

### 4.1 Keyword

PostgreSQL 使用：

- `search_vector @@ plainto_tsquery('simple', query)`；
- `ts_rank_cd` 相关性；
- 规范化正文包含匹配作为中文短关键词和精确片段补充；
- 完全包含命中归一化为 `1.0`。

SQLite 只用于测试，采用 SQL `contains`，不伪装 PostgreSQL 全文能力。

### 4.2 Semantic

检索 Query 使用与入库一致的：

```text
provider = local_qwen
model = qwen3-embedding:0.6b
dimension = 512
```

生产环境使用 pgvector cosine distance 在数据库内排序和 LIMIT，并在 SQL 中额外
限制 Embedding Provider、Model 和 Dimension，防止不同向量空间混用。

### 4.3 Hybrid

Keyword 和 Semantic 各自先 Oversampling，再按 `memory_id` 合并。一个 Memory
同时被两路命中时只返回一次，并保留两路分数。

若真实 Embedding 服务不可用：

- Hybrid 返回关键词结果，`semantic_status=unavailable`；
- Semantic-only 直接抛出稳定 Embedding 错误；
- 不生成随机向量或 Mock 分数。

## 5. 排序策略

默认权重：

| 因素 | 默认权重 | 归一化方式 |
|---|---:|---|
| 语义相似度 | 0.45 | cosine 截断到 0..1，负相关与正交值为 0 |
| 关键词相关性 | 0.25 | 全文 rank/包含分数截断到 0..1 |
| 重要性 | 0.12 | Classification 的 0..1 分数 |
| 置信度 | 0.10 | Classification 的 0..1 分数 |
| 时间新鲜度 | 0.05 | 默认 30 天半衰期指数衰减 |
| 使用情况 | 0.03 | 访问新鲜度与饱和访问频率 |

所有因素先归一化，再除以总权重计算加权平均。没有直接把不同量纲的原始分数相加。

访问频率使用饱和函数，防止高频旧记录无限放大；最近访问时间默认使用 7 天半衰期。

## 6. 检索结果

每条结果包含：

- `memory_id`；
- `content`；
- `memory_type` 和 `memory_scope`；
- `relevance_score`；
- `confidence_score`；
- `source_reference`；
- 可选 `keyword_score` 和 `semantic_score`；
- 可观测的归一化 `ranking_factors`。

最终结果先应用最低相关性阈值，再截取 Top-K。未显式传入 Top-K 或阈值时使用部署
配置，客户端不能突破部署最大 Top-K。

## 7. 配置

```dotenv
MEMORY_RETRIEVAL_DEFAULT_TOP_K=5
MEMORY_RETRIEVAL_MAX_TOP_K=50
MEMORY_RETRIEVAL_OVERSAMPLE_FACTOR=4
MEMORY_RETRIEVAL_MINIMUM_RELEVANCE=0.25
MEMORY_RETRIEVAL_SEMANTIC_WEIGHT=0.45
MEMORY_RETRIEVAL_KEYWORD_WEIGHT=0.25
MEMORY_RETRIEVAL_IMPORTANCE_WEIGHT=0.12
MEMORY_RETRIEVAL_CONFIDENCE_WEIGHT=0.10
MEMORY_RETRIEVAL_RECENCY_WEIGHT=0.05
MEMORY_RETRIEVAL_ACCESS_WEIGHT=0.03
MEMORY_RETRIEVAL_RECENCY_HALF_LIFE_DAYS=30
MEMORY_RETRIEVAL_ACCESS_HALF_LIFE_DAYS=7
```

配置会拒绝：

- 默认 Top-K 大于最大 Top-K；
- 所有排序权重同时为 0；
- 非法阈值、权重和半衰期。

## 8. 文件变更

### 新增

- `app/memory/retrieval/schemas.py`：Query、候选、结果和响应结构；
- `app/memory/retrieval/repository.py`：数据库级权限过滤和两路召回；
- `app/memory/retrieval/ranking.py`：归一化排序策略；
- `app/memory/retrieval/service.py`：检索编排、合并、阈值和访问追踪；
- `app/memory/retrieval/factory.py`：应用装配；
- `app/memory/retrieval/__init__.py`：公共接口；
- `tests/integration/test_memory_retrieval.py`：检索集成测试；
- `docs/phase-11.6-report.md`：本报告。

### 修改

- `app/core/config.py`：增加 Memory Retrieval 配置和一致性校验；
- `.env.example`：增加配置示例；
- `README.md`：增加 Phase 11.6 报告索引。

## 9. 数据库变更

本阶段无 Alembic 迁移。

继续复用 Phase 11.2/11.5 已有：

- `search_vector` GIN 索引；
- `embedding vector(512)` HNSW cosine 索引；
- `user_id`、Scope、Status 和 Expiration 索引；
- `last_accessed_at` 和 `access_count` 字段。

## 10. 自动化测试

新增 11 个 Retrieval 测试，覆盖：

- 关键词检索的用户、状态和过期过滤；
- Session Conversation 隔离；
- pgvector 语义检索契约和最低阈值；
- Hybrid 合并去重；
- Embedding 不可用时的透明降级；
- Semantic-only 错误传播；
- Top-K、部署最大值和部署默认值；
- Session 查询必须携带 Conversation；
- 因素归一化和时间衰减；
- 无效配置拒绝；
- 访问次数和最后访问时间更新。

定向回归：

```text
48 passed
```

全量回归：

```bash
PYTHONPYCACHEPREFIX=/tmp/llm-backend-phase116-pycache \
python3 -m compileall -q app scripts tests migrations

.venv/bin/pytest
```

真实结果：

```text
307 passed in 2.79s
```

## 11. 真实 PostgreSQL / Ollama 验收

环境：

- PostgreSQL 17 + pgvector Docker；
- Ollama；
- `qwen3-embedding:0.6b`；
- 真实 Storage 入库和 Hybrid Retrieval。

结果：

```text
semantic_status=applied
keyword_candidates=1
semantic_candidates=2
result_count=2
target_found=True
cross_user_hidden=True
access_count=1
```

这验证了 PostgreSQL 关键词通道、真实 Query Embedding、pgvector 召回、用户隔离和
访问追踪。验收临时数据已清理。

## 12. 当前边界

1. 当前没有可信 Tenant 模型，因此只声明 User/Session 隔离，不虚构 tenant 能力。
2. 中文全文检索目前使用 `simple` 配置并辅以包含匹配；生产级中文分词需要独立插件和迁移评估。
3. Retrieval 尚未构建 Token Budget Memory Context；该能力属于后续 Agent 集成阶段。
4. 本阶段只识别完全相同 `memory_id` 的两路重复；语义去重和冲突合并属于 Phase 11.7。
5. 检索已更新 access_count，但完整 Memory 使用可观测指标将在后续集成阶段统一接入。
6. 尚未公开 Memory Retrieval HTTP API，当前供内部 Service/Agent 调用。

## 13. 阶段验收

- [x] 实现 `MemoryRetriever`。
- [x] 实现 PostgreSQL 关键词检索。
- [x] 实现真实 Embedding + pgvector 语义检索。
- [x] 实现混合召回和按 ID 去重。
- [x] SQL 内完成用户、Scope、状态、过期和 Conversation 过滤。
- [x] 实现可配置归一化排序。
- [x] 支持 Top-K 和最低相关性阈值。
- [x] 返回要求的 Memory 字段和来源引用。
- [x] 通过自动化测试和真实 PostgreSQL/Ollama 验收。
- [x] 未进入 Phase 11.7。

Phase 11.6 已完成，等待确认后再进入 Phase 11.7。
