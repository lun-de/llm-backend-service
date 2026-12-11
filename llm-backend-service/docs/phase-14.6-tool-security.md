# Phase 14.6：Tool Security Guard

## 交付内容

- Tool Definition 增加权限、风险、审批要求和执行隔离 Profile。
- ToolExecutor 在 Handler 前执行参数 Schema、Secret 扫描、Policy Engine 和风险判断。
- 高风险 Tool 返回 `TOOL_APPROVAL_REQUIRED`，不会因 LLM 发起调用而直接执行。
- Tool Output 在返回模型前按不可信内容执行 Prompt Injection 检测和 PII 脱敏。
- 现有普通 Python Tool 明确标记为 `in_process_restricted`，没有宣称为强 Sandbox。
