# Phase 11.2：Memory Core 与数据模型实现报告

## 1. 本阶段实现内容

Phase 11.2 已建立独立的 Agent Memory Core，但尚未进入候选提取、分类、Redis 短期存储、混合检索或 Agent Runtime 集成。

本阶段完成：

- 四种 Memory Type：`episodic`、`semantic`、`preference`、`procedural`。
- 两种独立 Memory Scope：`session`、`user`。
- Source Type 和生命周期 Status 枚举。
- 严格、不可变的 Pydantic 创建结构、来源引用和领域快照。
- 用户隔离的 `memory_record` SQLAlchemy ORM。
- 固定 512 维 pgvector 字段、PostgreSQL `tsvector` 字段和 Embedding Profile。
- 用户范围 Repository：创建、按用户读取、分页过滤和计数。
- Alembic `0008_memory_core` 迁移。
- 用户/状态/类型/Scope/过期时间索引、精确去重部分唯一索引、GIN 和 HNSW 索引。
- 数据库 Check Constraint、会话外键和明显凭据的 Core 层最小防线。
- Memory Core 和 Repository 自动化测试。

## 2. 架构设计说明

### 2.1 四种状态继续分离

`memory_record` 是全新的长期记忆主表，没有复用：

- Conversation History 的 `conversation` / `message`；
- Agent State 的 `agent_task` / `agent_execution_event`；
- RAG 的 `document_chunk`；
- Redis 短期记忆（将在 Phase 11.5 实现）。

因此删除会话、结束 Agent 任务和更新知识库都不会隐式改变长期 Memory 的主体身份。

### 2.2 Type 和 Scope 是独立维度

例如同一个 `PREFERENCE` 可以是当前会话有效的 `SESSION` Scope，也可以是跨会话有效的 `USER` Scope。代码没有把“偏好”直接等价为“长期”，后续 Classification 才决定具体范围。

当前项目不存在可信 Tenant 身份、租户成员关系和 `tenant_id`，因此没有暴露 `TENANT` Scope。仅增加字段而没有可信认证上下文会制造虚假的租户隔离能力。

### 2.3 权限边界

- `MemoryRepository.get_for_user()` 同时使用 `memory_id + user_id`。
- list/count 同样强制携带 `user_id`。
- `conversation_id` 和 `source_reference` 只用于来源追溯，不作为 Memory 授权依据。
- 后续 API 只能从现有认证依赖获得 `user_id`，不能信任客户端提交的归属字段。

### 2.4 向量和全文检索边界

Phase 11.2 只建立：

- `embedding vector(512)`；
- `search_vector tsvector`；
- HNSW cosine 索引；
- GIN 全文索引；
- Embedding Provider、Model 和 Dimension 字段。

真正的 Embedding 生成、原子写入、全文向量维护、混合检索和排名将在 Phase 11.5/11.6 实现。当前没有对外 Memory 写入或搜索 API，不会把尚未实现的存储能力描述成可用功能。

## 3. 代码变更清单

### 新增

- `app/memory/__init__.py`：Memory 领域包公共出口。
- `app/memory/core/enums.py`：Type、Scope、Source Type 和 Status。
- `app/memory/core/schemas.py`：创建结构、来源引用、领域快照、规范化和 hash。
- `app/memory/core/security.py`：最明显凭据格式和秘密字段名的 Core 层拒绝。
- `app/models/memory.py`：长期记忆 ORM、约束和元数据索引。
- `app/repositories/memory_repository.py`：显式用户隔离的数据访问。
- `migrations/versions/0008_memory_core.py`：PostgreSQL/pgvector 数据库迁移。
- `tests/unit/test_memory_core.py`：领域结构和安全边界测试。
- `tests/integration/test_memory_repository.py`：Repository、用户隔离和精确去重测试。
- `docs/phase-11.2-report.md`：本报告。

### 修改

- `app/models/__init__.py`：让 Alembic 加载 Memory 元数据。
- `app/models/document_chunk.py`：补齐 Phase 9 已存在的 HNSW ORM 元数据声明，消除 Alembic 漂移误报；没有修改数据库结构。
- `tests/unit/test_models.py`：验证 Memory PostgreSQL DDL、512 维、tsvector 和索引。
- `README.md`：增加 Phase 11.2 文档索引。

## 4. 核心代码讲解

### 4.1 `MemoryCreate`

这是未来 Memory Service/Manager 的内部写入边界：

- `extra='forbid'`，拒绝未声明字段；
- 对象 frozen，创建后不可原地修改；
- 分数限制在 0 到 1；
- `SESSION` Scope 必须提供 `conversation_id`；
- `expires_at` 必须带时区；
- 来源必须至少提供 message、agent task 或 request 标识之一；
- 不保存完整对话，只保存规范化 Memory 内容和最小来源标识；
- 拒绝明显的私钥、Bearer Token、密码/API Key 赋值和 secret-bearing JSON key。

这层检查是最小防线，不代替 Phase 11.4 的完整敏感信息策略。

### 4.2 内容规范化和精确去重

`normalize_memory_content()` 只用于比较：去除首尾空白、合并连续空白并做 `casefold()`。最终展示仍保存经过 trim 的原始内容。

`content_hash` 使用：

```text
SHA-256(memory_type + NUL + normalized_content)
```

数据库部分唯一索引只约束 active 记录的：

```text
(user_id, memory_type, content_hash) WHERE status = 'active'
```

因此：

- 同一用户不能并发插入相同类型、相同内容的 active Memory；
- 不同用户互不影响；
- 不同 Memory Type 不会错误互相去重；
- 被 superseded/expired/deleted 的历史版本不会阻止新 active 版本。

语义去重和冲突判断留在 Phase 11.7。

### 4.3 Repository 事务规则

Repository 负责构造 SQL 和 `flush()`，不执行 `commit()`。后续 Memory Manager 才是事务边界，可以在同一个事务中保存 Memory、更新旧版本并追加审计事件。

`create()` 还会验证：

- `embedding_dimension` 只能是 512；
- 提供 embedding 时，其实际长度必须等于维度；
- Embedding Profile 与记录一起固化。

## 5. 数据库变更

### 5.1 Alembic

```text
0007_agent_api -> 0008_memory_core
```

真实 Docker PostgreSQL 已执行 `alembic upgrade head`，当前 `alembic_version`：

```text
0008_memory_core
```

### 5.2 `memory_record`

主要字段：

- 身份：`id`、`user_id`、可空 `conversation_id`；
- 语义：`memory_type`、`memory_scope`、`content`、`summary`、`structured_data`；
- 评分：`importance_score`、`confidence_score`；
- 来源：`source_type`、`source_reference`；
- 状态：`status`、`expires_at`、`last_accessed_at`、`access_count`、`version`；
- 去重：`normalized_content`、`content_hash`；
- 检索：`search_vector`、`embedding vector(512)`；
- Profile：`embedding_provider`、`embedding_model`、`embedding_dimension`；
- 审计时间：`created_at`、`updated_at`。

没有 `tenant_id`，原因是当前项目没有可信多租户身份模型。

### 5.3 真实 PostgreSQL 验证

数据库实际存在 8 个索引：

- 主键；
- 用户 + 状态 + 更新时间；
- 用户 + 类型 + 状态；
- 用户 + Scope + 状态；
- 过期时间；
- active 精确去重部分唯一索引；
- `search_vector` GIN；
- `embedding` HNSW + `vector_cosine_ops`。

数据库实际存在 13 条约束，包括类型/Scope/状态/来源白名单、评分范围、非负访问次数、版本、512 维 Profile、非空正文、Session Conversation 要求、外键和主键。

`alembic check` 最终结果：

```text
No new upgrade operations detected.
```

## 6. 测试报告

### 6.1 编译检查

```bash
PYTHONPYCACHEPREFIX=/tmp/llm-backend-phase112-pycache \
python3 -m compileall -q app scripts tests migrations
```

结果：通过。

### 6.2 Phase 11.2 定向测试

```bash
.venv/bin/pytest \
  tests/unit/test_memory_core.py \
  tests/unit/test_models.py \
  tests/integration/test_memory_repository.py -q
```

结果：`17 passed`。

覆盖场景包括：

- Type/Scope 独立性；
- 内容规范化和稳定 hash；
- Session Scope 必须关联 Conversation；
- 评分和时区校验；
- 明显凭据拒绝；
- 最小来源标识；
- PostgreSQL DDL 和索引声明；
- 创建、列表、过滤、计数；
- 跨用户读取隔离；
- active 精确重复并发兜底；
- 512 维和向量长度校验。

### 6.3 全量回归

```bash
.venv/bin/pytest
```

结果：`242 passed in 2.34s`。

Phase 11.1 的基线为 227 个测试；本阶段增加的 Memory 测试已纳入全量回归，Phase 1–10 原有测试未受影响。

## 7. 潜在问题与下一阶段边界

1. 当前没有 Memory API，也没有任何自动写入路径。
2. `embedding` 和 `search_vector` 已建模，但还没有生成/维护逻辑。
3. Core 层只阻止明显凭据，不等于完整 PII/敏感信息识别；Phase 11.4 必须补齐。
4. `source_reference` 只是标识；未来 Service 必须先验证来源属于当前用户。
5. 当前没有 Tenant，不能对外宣称租户级 Memory。
6. 精确 hash 去重已完成，语义去重、冲突合并和版本更新留在 Phase 11.7。
7. Redis Short-term Memory、事务化长期存储和审计事件留在 Phase 11.5。
8. PostgreSQL 特有索引无法由 SQLite 等价验证，因此已经使用真实 pgvector 容器验收。

## 8. 阶段验收

- [x] Memory Type 与 Scope 分离。
- [x] 未虚构 Tenant Scope。
- [x] Pydantic Memory Schema 已实现。
- [x] SQLAlchemy ORM 已实现。
- [x] Repository 所有读取均显式携带 `user_id`。
- [x] Alembic `0008_memory_core` 已创建并在真实 PostgreSQL 执行。
- [x] pgvector 固定 512 维、GIN/HNSW 和必要业务索引已验证。
- [x] 不复制完整原始对话，来源只保存最小引用。
- [x] 明显秘密数据有 Core 层拒绝防线。
- [x] 全量 `242 passed`。
- [x] 未进入 Phase 11.3。

Phase 11.2 到此完成并停止，等待确认后再实施 Memory Extraction。
