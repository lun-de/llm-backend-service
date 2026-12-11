"""项目内 Checkpointer 生命周期协议。"""

from typing import Protocol

from langgraph.checkpoint.base import BaseCheckpointSaver


class WorkflowCheckpointer(Protocol):
    """隐藏具体 Saver 初始化与关闭方式。"""

    @property
    def saver(self) -> BaseCheckpointSaver: ...

    async def setup(self) -> None: ...

    async def close(self) -> None: ...
