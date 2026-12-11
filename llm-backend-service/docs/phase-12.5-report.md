# Phase 12.5：LangGraph Core 与内存执行引擎实施报告

> 日期：2026-11-27  
> 状态：完成

## 实现内容

- 引入官方 `langgraph>=1.2.19,<1.3`。当前企业镜像最高可安装版本为 1.2.19。
- 新增可扩展 `BaseWorkflowState`，运行时 Service 与 Checkpoint State 分离。
- 新增确定性 Reducer：稳定去重、Node/Branch 同键幂等重放、冲突明确失败。
- 新增 `WorkflowRuntimeContext`，可信身份和不可序列化依赖不进入 State。
- 新增版本化 `WorkflowDefinition`、可冻结 `GraphRegistry`。
- 新增进程级 `GraphCompiler`，同一 Graph 只编译一次。
- 新增统一异步 `WorkflowEngine.invoke/stream`。
- 新增开发/测试 `InMemoryWorkflowCheckpointer`。
- 验证条件路由、Runtime Context、流式 Node Update、编译复用和 thread 隔离。

## 实际兼容性调整

LangGraph 1.2.19 的 `checkpoint_ns` 是 Subgraph 内部命名空间。测试证明将其用作任意业务版本前缀会导致状态查询把它解析成不存在的 Subgraph。因此顶层 Graph 只使用服务端生成、全局唯一的 `thread_id`；业务版本由 Workflow Task 冻结，`checkpoint_ns` 保留给 LangGraph Subgraph。

## 测试

```text
Phase 12.5 定向测试：5 passed
完整回归：336 passed in 3.63s
```

相较 Phase 12 基线新增 5 项测试，原有 331 项测试无退化。

## 阶段边界

本阶段没有新增业务表、PostgreSQL Checkpointer、Worker、审批、Workflow API 或综合对账图。它们继续按 Phase 12.6—12.12 实施。
