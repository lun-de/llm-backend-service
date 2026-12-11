# Phase 14.3：可信 Security Context

## 交付内容

- 新增不可变 `SecurityContext`、`AuthenticationContext` 和 `ResourceScope`。
- 子 Agent 通过权限交集派生上下文，不能提升权限或扩大资源范围。
- 开发环境保留 `X-User-ID`，但租户固定由部署配置提供。
- 生产环境忽略身份 Header，只接受后端验证的 HS256 Bearer Token。
- Token 的角色和权限声明不直接进入 Security Context，后续由 RBAC/ABAC 数据库加载。
- 旧的 `get_current_user_id` 保持兼容，但身份来源已经统一到 Security Context。

## 安全边界

原始 Bearer Token 不进入日志、数据库、Agent State 或 Checkpoint。异步 Worker 不能依赖 HTTP ContextVar，后续阶段将从持久化任务身份重新构造可信上下文。
