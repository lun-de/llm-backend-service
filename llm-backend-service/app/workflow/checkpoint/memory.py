"""仅供开发和测试的内存 Checkpointer。"""

from langgraph.checkpoint.memory import InMemorySaver


class InMemoryWorkflowCheckpointer:
    """进程退出后状态会丢失，生产环境不得使用。"""

    def __init__(self) -> None:
        self._saver = InMemorySaver()

    @property
    def saver(self) -> InMemorySaver:
        return self._saver

    async def setup(self) -> None:
        """内存 Saver 不需要建表。"""

    async def close(self) -> None:
        """内存 Saver 没有外部连接。"""
