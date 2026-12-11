# Phase 12.8：流程编排与可靠性

## 实现

- `Send` Fan-out、Reducer Fan-in、`Command` 动态路由和条件终止。
- `NodeExecutionPolicy` 提供最大尝试次数、节点超时、指数退避和显式 Fallback。
- 错误分为瞬时、外部服务、业务校验、永久和未知错误；只有明确可恢复错误才重试。
- Node Execution 已预留唯一 `idempotency_key`，外部写操作可在重放前查重。

## 验证

测试覆盖并行聚合、动态路由、第三次重试成功、永久错误不重试、Timeout 分类和 Fallback。

