"""Memory Storage 稳定业务异常。"""


class MemoryStorageError(Exception):
    """存储编排异常基类，不暴露数据库驱动细节。"""


class MemoryNotSavableError(MemoryStorageError):
    """分类决策不允许自动保存。"""


class MemoryNotFoundError(MemoryStorageError):
    """当前用户看不到目标 Memory，或目标已不再有效。"""


class StaleMemoryVersionError(MemoryStorageError):
    """乐观锁版本不一致，调用方必须重新读取后再决定。"""


class DuplicateMemoryError(MemoryStorageError):
    """修订后的正文与另一条有效 Memory 冲突。"""
