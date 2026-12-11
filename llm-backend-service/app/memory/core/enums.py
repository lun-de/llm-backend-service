"""Memory 类型、访问范围、来源和生命周期状态。"""

from enum import StrEnum


class MemoryType(StrEnum):
    """记忆表达的业务语义；与保存范围是两个独立维度。"""

    EPISODIC = "episodic"
    SEMANTIC = "semantic"
    PREFERENCE = "preference"
    PROCEDURAL = "procedural"


class MemoryScope(StrEnum):
    """记忆可被使用的范围。

    当前项目没有可信 tenant 身份，因此 V1 只开放会话级和用户级范围；不能仅
    通过添加一个 tenant_id 字段就宣称实现了租户隔离。
    """

    SESSION = "session"
    USER = "user"


class MemorySourceType(StrEnum):
    """记忆候选的来源类型，不代表该来源已经通过权限校验。"""

    EXPLICIT = "explicit"
    CONVERSATION = "conversation"
    AGENT = "agent"
    MANUAL = "manual"


class MemoryStatus(StrEnum):
    """长期记忆的持久化生命周期状态。"""

    ACTIVE = "active"
    SUPERSEDED = "superseded"
    EXPIRED = "expired"
    DELETED = "deleted"
