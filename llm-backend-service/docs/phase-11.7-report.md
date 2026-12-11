# Phase 11.7：Memory Update & Lifecycle 实现报告

## 1. 本阶段实现内容

Phase 11.7 已实现 `MemoryManager`，统一处理记忆的语义去重、冲突确认、版本更新、
Supersede、过期、删除、审计和用户设置。

本阶段完成：

- 规范化哈希精确去重；
- Qwen Embedding + pgvector 用户范围内语义去重；
- 明确修正、结构化值变化和互斥值变化冲突检测；
- 冲突未确认时不修改旧 Memory；
- 确认冲突后创建新 Active 版本，并将旧记录标记为 Superseded；
- `supersedes_id` 新旧版本链；
- INSERT、UPDATE、MERGE、SUPERSEDE、EXPIRE、DELETE 全部动作；
- 追加式 `memory_audit_event`，不复制 Memory 正文；
- 用户设置和自动记忆开关；
- 查看、修改、删除、按 Scope 清除、查询来源和审计；
- 删除时同步清除向量和全文索引列；
- Retrieval 记录使用次数、最后访问时间和 retrieve 审计；
- 数据库迁移到 `0009_memory_management`。

本阶段没有进入 Agent Runtime 集成，也没有进入 Phase 11.8。

## 2. MemoryManager 决策流程

```text
ClassificationDecision + 来源 + 用户设置
                  |
                  v
          精确 Content Hash 查重
          |                   |
       命中 MERGE          未命中
                              |
                              v
                    生成真实 512 维 Embedding
                              |
                              v
              用户 + Type + Scope 内 pgvector 近邻
                              |
                 +------------+------------+
                 |                         |
             高度相似                    无近邻
                 |                         |
        冲突规则复核                      INSERT
        |              |
     非冲突 MERGE     冲突
                       |
             +---------+----------+
             |                    |
         未确认                已确认
   CONFIRMATION_REQUIRED       SUPERSEDE
       不改旧记录         旧 Superseded + 新 Active
```

所有 Embedding 网络调用都在最终写事务之前完成。状态变更、版本链和审计事件在同一
数据库事务中提交。

## 3. 去重策略

### 3.1 精确去重

继续使用：

```text
user_id + memory_type + normalized content hash + active
```

命中后直接复用现有记录，返回 `MERGE/exact_duplicate`，不会再次调用 Embedding。
数据库部分唯一索引继续处理并发最终裁决。

### 3.2 语义去重

精确内容不同后，使用与存储一致的：

- Provider：`local_qwen`；
- Model：`qwen3-embedding:0.6b`；
- Dimension：512；
- PostgreSQL pgvector cosine similarity。

候选 SQL 先限制：

- `user_id`；
- `memory_type`；
- `memory_scope`；
- Session 的 `conversation_id`；
- `status=active`；
- 尚未过期；
- 相同 Embedding Profile。

默认语义重复阈值为 `0.92`。高于阈值且没有冲突证据时返回 MERGE，不保存第二条
近义 Memory。

## 4. 冲突检测

语义相似并不直接等于冲突。`MemoryConflictDetector` 只在以下明确证据存在时判断
冲突：

1. 上游标记为明确修正；
2. 新旧 `structured_data` 同名字段值发生变化；
3. 同一互斥值组发生变化，例如：
   - 今天、昨天、前天；
   - 中文、英文；
   - 开启、关闭。

默认冲突近邻阈值为 `0.75`。

### 未确认冲突

- 返回 `CONFIRMATION_REQUIRED`；
- 旧记录保持 Active；
- 不生成新 Active 记录；
- 追加不含正文的 reject 审计。

### 已确认冲突

- 旧记录改为 `superseded`；
- 新记录成为 `active`；
- 新记录 `supersedes_id` 指向旧记录；
- 新版本号为旧版本号加一；
- 旧正文和旧向量保留在 Superseded 历史记录中；
- 普通 Retrieval 只查询 Active，因此不会返回旧版本。

Session Scope 只与相同 Conversation 的 Session Memory 比较。临时“本次改成前天”
不会与 User Scope 的长期“默认昨天”发生 Supersede。

## 5. 更新动作

| 动作 | 行为 |
|---|---|
| INSERT | 创建新的有效 Memory、全文索引、向量和 insert 审计 |
| UPDATE | 使用 `expected_version` 原子修改指定 Memory，重新生成向量 |
| MERGE | 精确或语义重复时复用已有记录，不复制保存 |
| SUPERSEDE | 保留旧记录，创建带历史链接的新 Active 版本 |
| EXPIRE | 状态改为 expired，普通检索立即排除 |
| DELETE | 状态改为 deleted，同时清除 embedding 和 search_vector |

UPDATE、DELETE 和 EXPIRE 均使用：

```text
id + user_id + status=active + expected_version
```

版本不一致返回 `StaleMemoryVersionError`，不会覆盖并发修改。

## 6. 生命周期和审计

生命周期覆盖：

- 创建：insert；
- 使用：access_count、last_accessed_at、retrieve audit；
- 更新：update；
- 历史归档：superseded；
- TTL/手动过期：expired；
- 用户删除：deleted。

`memory_audit_event` 是追加式记录，字段包括：

- user_id、memory_id、request_id；
- event_type、actor_type、reason_code；
- old_version、new_version；
- 不含正文的白名单 `event_data`；
- created_at。

审计表不复制完整 Memory 内容，因此删除后不能通过审计事件恢复用户正文。

## 7. 用户控制

`MemoryManager` 已提供内部服务方法：

- `list_memories()`：查看自己的 Memory；
- `get_memory()`：查看详情和来源引用；
- `update()`：修改指定 Memory；
- `delete()`：删除指定 Memory；
- `clear_scope()`：清除 User 或特定 Conversation 的 Session Memory；
- `list_audit()`：查询自己的版本与操作来源；
- `get_user_setting()` / `update_user_setting()`：管理用户策略。

用户设置包括：

- `memory_enabled`；
- `auto_extract_enabled`；
- `allowed_types`；
- `short_term_ttl_seconds`；
- `retrieval_top_k`；
- `context_token_budget`；
- 固定严格敏感信息策略；
- 乐观锁 version。

默认 `auto_extract_enabled=false`。关闭自动记忆不会删除已有 Memory；关闭
`memory_enabled` 后 Retrieval 返回空结果，也不会调用 Embedding。

用户参数不能突破部署层 TTL、Top-K 和 Context Token Budget 上限。

## 8. 删除一致性

删除在同一 PostgreSQL 事务中完成：

1. 校验 user_id、Active 状态和 version；
2. 状态改为 deleted；
3. `embedding=NULL`，从 HNSW 候选中移除；
4. `search_vector=NULL`，从 GIN 候选中移除；
5. 设置 deleted_at；
6. version 加一；
7. 写 delete 审计；
8. 提交事务。

因此已删除 Memory 不会通过关键词或向量检索重新返回。项目当前没有独立 Memory
缓存，所以不存在需要额外失效的缓存副本。

## 9. 数据库迁移

新增迁移：

```text
0008_memory_core -> 0009_memory_management
```

### memory_record 新字段

- `supersedes_id`：指向被取代的旧记录；
- `deleted_at`：逻辑删除时间。

### 新表 memory_audit_event

保存追加式操作审计，不复制 Memory 正文。

### 新表 memory_user_setting

保存用户 Memory 开关、允许类型、TTL、Top-K、Context Budget 和乐观锁版本。

本机 Docker PostgreSQL 已真实升级并确认：

```text
alembic_version=0009_memory_management
memory_audit_event exists
memory_user_setting exists
```

## 10. 配置

```dotenv
MEMORY_MANAGEMENT_DUPLICATE_SIMILARITY_THRESHOLD=0.92
MEMORY_MANAGEMENT_CONFLICT_SIMILARITY_THRESHOLD=0.75
MEMORY_MANAGEMENT_CANDIDATE_LIMIT=10
MEMORY_USER_CONTEXT_TOKEN_BUDGET_MAX=8000
```

配置强制冲突阈值不能高于重复阈值。

## 11. 文件变更

### 新增

- `app/memory/management/manager.py`：统一 MemoryManager；
- `app/memory/management/conflict.py`：保守冲突检测；
- `app/memory/management/schemas.py`：命令、动作、审计和设置结构；
- `app/memory/management/factory.py`：应用装配；
- `app/memory/management/__init__.py`：公共接口；
- `app/repositories/memory_audit_repository.py`：审计和设置 Repository；
- `migrations/versions/0009_memory_management.py`：数据库迁移；
- `tests/integration/test_memory_management.py`：Manager 集成测试；
- `docs/phase-11.7-report.md`：本报告。

### 修改

- `app/models/memory.py`：Supersede、删除、审计和设置 ORM；
- `app/models/__init__.py`：注册新模型；
- `app/repositories/memory_repository.py`：近邻、Supersede、Expire、Scope Clear；
- `app/memory/storage/lifecycle.py`：过期操作审计；
- `app/memory/retrieval/service.py`：用户开关和 retrieve 审计；
- `app/memory/retrieval/schemas.py`：检索 request_id；
- `app/memory/core/schemas.py`：版本链和删除时间；
- `app/core/config.py`、`.env.example`：管理策略配置；
- `README.md`：报告索引。

## 12. 自动化测试

新增 12 个 Memory Management 集成测试，覆盖：

- INSERT 和不含正文的审计；
- 精确重复不重复 Embedding；
- 语义近重复 MERGE；
- 未确认冲突不修改旧记录；
- 确认冲突 Supersede 和历史链；
- Session 临时覆盖不修改长期偏好；
- UPDATE 乐观锁和 Embedding 失败安全；
- DELETE 清空索引并无法检索；
- Scope Clear 的用户/Conversation 隔离；
- 自动记忆开关和关闭 Retrieval；
- 跨用户读取、更新、删除拒绝；
- 手动过期和设置版本冲突。

定向测试：

```text
36 passed
```

全量回归：

```bash
PYTHONPYCACHEPREFIX=/tmp/llm-backend-phase117-pycache \
python3 -m compileall -q app scripts tests migrations

.venv/bin/pytest
```

真实结果：

```text
319 passed in 2.95s
```

## 13. 真实 PostgreSQL / Ollama 验收

环境：PostgreSQL 17 + pgvector、Ollama、`qwen3-embedding:0.6b`。

真实输入语义：

- 旧：订单默认业务日期为昨天；
- 新：以后订单默认业务日期改为前天；
- 新信息标记为明确修正并确认。

真实结果：

```text
insert_action=insert
update_action=supersede
similarity=0.894560
old_status=superseded
supersedes_link=True
old_audit_events=2
delete_status=deleted
vector_removed=True
```

验收临时 Memory、审计和用户设置均已清理。

## 14. 当前边界

1. 用户控制目前是内部 Service 能力，尚未在 HTTP API 暴露；Agent 集成属于 11.8。
2. 冲突检测使用确定性修正标记、结构化值和互斥值规则；复杂开放域事实冲突仍应要求确认。
3. 语义 MERGE 默认复用已有记录，不自动拼接两段正文，避免模型生成内容污染已确认事实。
4. 普通 UPDATE 原地增加 version 并记录审计；事实替换使用 SUPERSEDE 保留完整旧正文。
5. 项目仍没有可信 Tenant 模型，只声明严格 User/Session 隔离。
6. Superseded 历史保留向量但状态过滤保证无法正常召回；用户 DELETE 会清空当前记录向量。

## 15. 阶段验收

- [x] 实现 `MemoryManager`。
- [x] 实现精确与语义去重。
- [x] 实现保守冲突检测和用户确认门禁。
- [x] 实现 INSERT/UPDATE/MERGE/SUPERSEDE/EXPIRE/DELETE。
- [x] 实现必要历史版本链和追加式审计。
- [x] 实现查看、修改、删除、Scope Clear、自动记忆开关和来源查询。
- [x] 删除同步清除向量和全文索引。
- [x] 实现用户/Conversation 隔离和乐观并发。
- [x] 完成数据库迁移、全量测试和真实 Ollama/pgvector 验收。
- [x] 未进入 Phase 11.8。

Phase 11.7 已完成，等待确认后再进入 Phase 11.8。
