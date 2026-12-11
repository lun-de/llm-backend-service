"""Agent 持久化领域异常。"""


class AgentPersistenceError(Exception):
    """持久化失败的安全基类，不包含数据库内部详情。"""


class AgentStateTooLargeError(AgentPersistenceError):
    """State 或事件超过持久化大小上限。"""


class StaleAgentStateError(AgentPersistenceError):
    """调用方试图用旧快照覆盖更新状态。"""


class UnsafeAgentResumeError(AgentPersistenceError):
    """任务没有足够的幂等与副作用证明，禁止恢复执行。"""
