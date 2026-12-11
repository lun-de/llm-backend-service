# Phase 11.5：Memory Storage 实现报告

## 1. 本阶段实现内容

Phase 11.5 已完成短期和长期 Memory 的持久化管理，并复用 Phase 11.2 的
PostgreSQL `memory_record`、pgvector、GIN/HNSW 索引及 Phase 9 的本地 Qwen
Embedding 能力。

本阶段完成：

- `MemoryStorageService`：分类决策到持久化记录的统一事务编排；
- `MemoryEmbeddingService`：复用 `qwen3-embedding:0.6b` 生成 512 维向量；
- `MemoryLifecycleService`：到期批量清理和会话结束处理；
- `MemoryRepository` 写能力扩展：幂等查重、原子修订、逻辑删除、到期处理；
- 短期 Memory 的会话隔离、TTL、更新与任务结束策略；
- 长期 Memory 的结构化数据、全文索引、向量、版本更新和逻辑删除；
- Embedding 先生成、数据库后写入，避免模型失败破坏现有有效 Memory；
- 数据库唯一索引和乐观锁共同处理重复与并发更新；
- SQLite 测试与 PostgreSQL 生产环境统一 UTC 时间领域契约。

本阶段没有公开新的 HTTP API，也没有进入 Phase 11.6 Retrieval。

## 2. 存储架构

```text
ClassificationDecision
        |
        v
MemoryStorageService
  ├─ 校验 should_save / Scope / 来源 / 敏感数据
  ├─ 检查有效重复项
  ├─ 结束只读事务
  ├─ MemoryEmbeddingService
  │    └─ 复用 Phase 9 EmbeddingService / Local Qwen
  └─ 单一数据库写事务
       └─ MemoryRepository -> PostgreSQL memory_record
                              ├─ JSONB 结构化数据
                              ├─ tsvector 全文索引
                              └─ vector(512)
```

短期和长期 Memory 共用一张表，但语义边界明确：

- 短期：`memory_scope=session`，强制包含 `conversation_id` 和过期时间；
- 长期：`memory_scope=user`，跨会话复用，可选过期时间；
- Agent State Checkpoint 继续存放在 Agent State 表，未被当作短期 Memory。

## 3. 核心服务

### 3.1 MemoryStorageService

`save()` 只接受 `should_save=true` 且处置为 `short_term` 或 `long_term` 的分类结果。
它使用可信编排层提供的 `user_id`，不允许模型输出决定数据归属。

保存顺序：

1. 通过 `MemoryCreate` 执行 Scope、来源、敏感信息和结构化数据校验；
2. 查询是否已有同用户、同 Type、同内容哈希的有效记录；
3. 结束只读事务；
4. 调用 Embedding；
5. 在一个短事务中写入正文、结构化数据、全文索引和向量；
6. 提交后返回 `MemoryRecord`。

重复保存返回同一有效记录并标记 `created=false`。并发重复由数据库部分唯一索引做
最终裁决，服务捕获唯一键冲突后返回另一请求已写入的记录。

### 3.2 MemoryEmbeddingService

Memory 没有引入第二套向量数据库或 Provider。它复用：

```text
EmbeddingService
  -> LocalQwenEmbeddingProvider
  -> qwen3-embedding:0.6b
  -> 512 dimensions
```

服务再次校验向量数量、维度和有限数，避免未来替换底层实现后破坏数据库契约。

### 3.3 MemoryLifecycleService

- `expire_due()`：按批次将已到期的有效记录标记为 `expired`；
- `complete_conversation()`：任务/会话结束时，仅将当前用户、当前 Conversation
  的 Session Memory 标记为 `expired`；
- 长期 Memory 和其他用户/会话的短期 Memory 不受影响；
- 生命周期处理采用状态更新，不物理删除审计记录。

## 4. 事务与一致性

### 4.1 Embedding 失败

新建和修订都在数据库写事务开始前完成 Embedding：

- 新建向量失败：不会产生半成品 Memory；
- 修订向量失败：原正文、原向量和原 version 保持不变；
- 不会先覆盖正文，再等待向量补偿。

### 4.2 数据库失败

任何数据库异常都会回滚当前写事务。修订后正文、结构化数据、全文索引、向量和
version 要么全部生效，要么全部不生效。

### 4.3 幂等和重复写入

应用层先按 `user_id + memory_type + content_hash + active` 查重；数据库层已有的
部分唯一索引继续作为并发最终防线。

### 4.4 乐观锁

修订和逻辑删除必须提交 `expected_version`。SQL 更新条件同时包含：

```text
id + user_id + status=active + version=expected_version
```

成功后 version 原子加一；版本已变化时返回 `StaleMemoryVersionError`，不会覆盖
并发请求的新结果。

### 4.5 逻辑删除

删除将状态改为 `deleted` 并增加 version。默认读取不返回 deleted 记录，数据库
记录仍保留用于审计和后续数据治理。

## 5. 全文索引和向量

Repository 在创建和修订时同步更新 `search_vector`：

- PostgreSQL：`to_tsvector('simple', content)`；
- SQLite 单测：保存规范化文本，保证测试无需模拟 PostgreSQL 函数。

Embedding 写入已有 `vector(512)` 列，继续使用已有 HNSW 索引；全文检索继续使用
已有 GIN 索引。本阶段没有重新引入向量数据库。

## 6. 文件变更

### 新增

- `app/memory/storage/schemas.py`：保存命令、修订和结果结构；
- `app/memory/storage/embedding.py`：Memory Embedding 适配层；
- `app/memory/storage/service.py`：保存、修订和逻辑删除事务；
- `app/memory/storage/lifecycle.py`：到期与会话结束处理；
- `app/memory/storage/exceptions.py`：稳定存储异常；
- `app/memory/storage/factory.py`：应用装配；
- `app/memory/storage/__init__.py`：公共接口；
- `tests/integration/test_memory_storage.py`：存储集成测试；
- `docs/phase-11.5-report.md`：本报告。

### 修改

- `app/repositories/memory_repository.py`：增加存储、版本和生命周期数据库操作；
- `app/memory/core/schemas.py`：恢复 SQLite 丢失的 UTC 时区标记；
- `README.md`：增加 Phase 11.5 报告索引。

## 7. 数据库变更

本阶段无 Alembic 迁移。

Phase 11.2 已经提供所需字段、约束和索引：

- `structured_data JSONB`；
- `search_vector TSVECTOR`；
- `embedding vector(512)`；
- `expires_at`、`status`、`version`；
- GIN、HNSW 和有效记录唯一索引。

## 8. 自动化测试

### 8.1 新增测试

新增 13 个 Storage 集成测试，覆盖：

- 长期 Memory、512 维向量和全文文本写入；
- 幂等保存且不重复调用 Embedding；
- 不可保存分类结果拒绝；
- 短期 Memory Conversation 强制约束和 TTL；
- 新建 Embedding 失败不产生记录；
- 原子修订、向量替换和 version 递增；
- 修订 Embedding 失败保留旧有效记录；
- 过期 version 拒绝且不调用 Embedding；
- 修订内容重复后的完整回滚；
- 用户隔离逻辑删除；
- 分批过期；
- 会话结束只清理当前用户短期 Memory；
- 512 维固定契约。

定向验证：

```text
41 passed
```

### 8.2 全量回归

```bash
PYTHONPYCACHEPREFIX=/tmp/llm-backend-phase115-pycache \
python3 -m compileall -q app scripts tests migrations

.venv/bin/pytest
```

真实结果：

```text
296 passed in 2.43s
```

## 9. 真实 PostgreSQL / Ollama 验收

验收环境：

- PostgreSQL 17 + pgvector Docker 容器；
- 宿主机端口 `5433`；
- Ollama；
- `qwen3-embedding:0.6b`；
- 真实 `MemoryStorageService.save()` 和 `revise()`。

真实结果：

```text
created=True
dimension=512
search_vector_present=True
initial_version=1
revised_version=2
```

验收临时数据已从数据库清理。

## 10. 当前边界

1. 本阶段没有公开 Memory 管理 API，HTTP 权限与管理接口按后续计划实现。
2. 本阶段保存已有分类结果，不自动串联 Conversation Extraction；Agent Hook 属于后续阶段。
3. `complete_conversation()` 已提供明确策略，但尚未挂到 Agent Runtime 结束 Hook。
4. 到期清理服务已实现，生产定时调度需要由部署层配置。
5. 修订采用原记录原地 version 递增；更复杂的冲突合并和历史版本策略属于后续阶段。
6. Retrieval、混合排序和 access_count 更新属于 Phase 11.6。

## 11. 阶段验收

- [x] 实现 `MemoryStorageService`。
- [x] 实现 `MemoryEmbeddingService`。
- [x] 实现 `MemoryLifecycleService`。
- [x] 扩展 `MemoryRepository`。
- [x] 实现短期会话隔离、TTL、更新和结束策略。
- [x] 实现长期结构化存储、全文索引、Embedding、版本和逻辑删除。
- [x] 实现写入事务、失败回滚、幂等和乐观锁。
- [x] 保证 Embedding 失败不覆盖已有有效 Memory。
- [x] 通过自动化测试和真实 PostgreSQL/Ollama 验收。
- [x] 未进入 Phase 11.6。

Phase 11.5 已完成，等待确认后再进入 Phase 11.6。
