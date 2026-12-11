# Phase 9.8：RAG Evaluation 与最终验收报告

## 1. 阶段结论

Phase 9.8 已完成，Phase 9 从架构、摄取、Chunk、Embedding、pgvector、Retrieval、Rerank/Context、无状态问答到 Evaluation 的计划闭环。

本阶段新增：

- `POST /api/v1/rag/evaluation`；
- Recall@K、Hit Rate@K、MRR；
- Citation Validity 与 Citation Source Accuracy；
- 受控本地命名数据集和有限 inline cases；
- 小型 Markdown 语料与问题集；
- 可重复真实 API 评估脚本及自动资源清理；
- Docker、pgvector、Ollama Embedding/Qwen 最终验收；
- 性能基线、README 与本报告。

没有配置真实 Judge Provider，因此 Answer Relevance、Faithfulness、Citation Support 明确返回 `not_evaluated`，没有用 Mock、关键词重合或固定值冒充。

## 2. 模块结构

```text
app/rag/evaluation/metrics.py   确定性检索与引用指标
app/rag/evaluation/dataset.py   受控目录 JSON 数据集加载
app/rag/evaluation/service.py   有上限的逐题运行和聚合
app/schemas/evaluation.py       请求、逐题结果、Judge 状态和聚合契约
scripts/run_rag_evaluation.py   临时 KB、上传、评估、报告和清理
tests/fixtures/rag_corpus/      两份小型可重复 Markdown 语料
tests/fixtures/rag_evaluation.json
data/rag_evaluation/phase9_smoke.json
```

Evaluation 复用 `RAGService.ask_with_trace()`。该方法只执行一次线上同款 RAG 链路，同时返回最终回答和本次真实 Retrieval 轨迹，避免为了计算 Recall/MRR 再做一次检索，也保证指标衡量的是模型真正看到的候选。

## 3. API 安全与资源边界

请求必须二选一：

1. `dataset_name`：只能由字母、数字、下划线和连字符组成，并只从配置目录读取对应 JSON；
2. `cases`：客户端直接提交有限 case。

默认 `RAG_EVALUATION_MAX_CASES=20`，部署上限最高允许配置到 100。重复 case ID、空 case、没有期望目标、同时提交或同时不提交两种来源都会拒绝。接口继续使用 `X-User-ID`/正式身份依赖进行 owner 查询，无权访问其他用户知识库时返回 404。

每个 case 可以使用：

- `expected_chunk_ids`：精确 Chunk 命中；
- `expected_document_ids`：文档级命中；
- `expected_content_markers`：用于 UUID 每次生成不同的可重复 fixture；
- `reference_answer`：保留给人工或未来真实 Judge，本阶段不据此伪造分数。

## 4. 确定性指标

### 4.1 Retrieval

```text
Recall@K = Top-K 命中的期望项数量 / 期望项总数
Hit Rate@K = Top-K 至少命中一个期望项时为 1，否则为 0
MRR = 第一个相关结果排名的倒数；无命中为 0
```

Chunk、Document 和内容标记是独立期望项，去重后分别计数。排名直接来自同一次 RAG 调用的最终 Retrieval 结果，包含当前 NoOp 或未来真实 Rerank 的最终顺序。

### 4.2 Citation

Citation Validity 按回答中 `[S#]` 的实际出现次数计算，未知引用使用 Phase 9.7 Citation Guard 的 `invalid_citation_count`。重复的有效 `[S1]` 会按多次引用计数。

Citation Source Accuracy 对每个唯一来源核对：

- chunk 是否来自本次检索；
- document ID；
- filename；
- chunk index；
- page number；
- section。

没有引用时两个引用指标返回 `null`，不把“未评估”伪装成 0 或 1。

## 5. Judge 指标边界

以下指标不能由 Source 白名单或简单词面规则可靠得出：

- Answer Relevance；
- Faithfulness；
- Citation Support。

当前响应为：

```json
{
  "status": "not_evaluated",
  "judge_model": null,
  "prompt_version": null,
  "answer_relevance": null,
  "faithfulness": null,
  "citation_support": null,
  "reason": "No real Judge provider is configured"
}
```

未来接入真实 Judge 时必须记录模型、Prompt 版本和原始逐项评分，且不能与确定性指标混成单一“准确率”。

## 6. 可重复脚本

执行：

```bash
.venv/bin/python scripts/run_rag_evaluation.py \
  --base-url http://localhost:8000 \
  --top-k 5 \
  --similarity-threshold 0.1 \
  --output /tmp/rag-evaluation.json
```

脚本流程：创建隔离临时知识库 → 上传 fixture 文档 → 同步解析/Chunk/512 维 Embedding → 调用 Evaluation → 输出 JSON → `finally` 删除临时知识库。清理请求失败时会保留原始评估异常并打印知识库 ID，便于人工补偿，不会用清理异常覆盖根因。

## 7. 自动化测试

新增覆盖：

- 多期望目标的 Recall@K、Hit Rate@K、MRR；
- 重复引用按实际次数计算；
- Source 身份和定位字段准确性；
- 无引用返回未评估；
- 命名数据集加载及路径穿越拒绝；
- case 批量上限和唯一 ID；
- Judge 未配置状态；
- API inline cases 与 case 来源二选一；
- 实际依赖必须返回 `RAGService`；
- Pydantic 模型级校验错误可安全序列化为 422。

最终结果：

```text
项目全量：142 passed
python -m compileall -q app scripts：通过
尾随空白检查：通过
```

## 8. Docker 与真实模型验收

环境：

```text
Python 3.12.12
Docker API
PostgreSQL 17 + pgvector
Redis 7.4
Ollama qwen3-embedding:0.6b（512 维）
Ollama qwen3:8b
```

两份 Markdown 成功同步进入 `ready`，真实评估 3 个 case 的聚合结果：

```text
Recall@5=1.0
Hit Rate@5=1.0
MRR=1.0
Citation Validity=1.0
Citation Source Accuracy=1.0
Judge=not_evaluated
```

这组 1.0 只表示预期资料被检索到、引用 ID 合法且来源字段与数据库一致，不表示答案语义准确率为 100%。首题实测中，Qwen 把来源里的 `192.168.88.1` 写成了 `196.168.88.1`，仍引用真实 `S1`；确定性引用指标不会也不应该声称能发现这种论断篡改。它需要未来真实 Faithfulness/Citation Support Judge 或人工评审。

## 9. 性能基线

最终镜像真实运行的两个同步文档摄取耗时为 1,314.35 ms 和 48.91 ms，第一份包含本地 Embedding 模型加载。优化前 Evaluation 为计算指标重复检索一次，3-case HTTP 总耗时 24,600.29 ms；改为 `ask_with_trace()` 复用同一次真实检索轨迹后降为 12,309.53 ms，减少约 50%。最终单题线上 RAG timing 为：

| 指标 | 平均 | P50 | 最大 |
|---|---:|---:|---:|
| retrieval_ms | 299.07 ms | 23.67 ms | 853.14 ms |
| generation_ms | 3,798.61 ms | 1,627.49 ms | 8,303.73 ms |
| total_ms | 4,101.63 ms | 2,484.82 ms | 8,330.07 ms |

这是本机单次小样本基线，不是并发容量承诺。第二题 retrieval 较高，是同一 Ollama 实例在 Chat 模型生成后重新使用 Embedding 模型的本机切换成本。未来做容量规划应增加预热、更多样本、并发分位数、模型常驻策略和宿主机资源记录。

## 10. 故障发现与修复

真实 Docker 验收发现 Evaluation 依赖接入时 `get_rag_service()` 的返回语句位置错误；使用依赖替换的 API 测试没有触发该路径。已修复并增加真实依赖回归测试。

同时发现原有统一异常处理会直接序列化 Pydantic 模型级校验 `ctx` 中的 `ValueError`，导致应返回 422 的请求变成 500。现已先使用 FastAPI `jsonable_encoder` 安全转换，并由 Evaluation 的二选一校验覆盖。

## 11. 资源清理与最终状态

验收前数据库为 1 个知识库、1 个文档、7 个 Chunk。脚本结束后恢复为相同的 `1,1,7`，临时 Knowledge Base、Document、Chunk、向量和原始文件已删除，用户原有数据未修改。

最终 Docker API、PostgreSQL 和 Redis 全部处于 healthy 状态。真实 Rerank 仍未配置，运行时继续诚实返回 `rerank_status=skipped/provider=none`。
