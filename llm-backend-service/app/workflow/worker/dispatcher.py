"""Workflow 提交通知；数据库中的 Task 才是事实来源。"""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID


class PostgresDispatcher:
    """独立 Worker 模式下无需内存队列；Worker 会轮询 PostgreSQL。"""

    async def dispatch(self, workflow_id: UUID) -> None:
        del workflow_id


class InProcessDispatcher:
    """开发模式快速唤醒执行器；进程重启后仍由数据库恢复任务。"""

    def __init__(self, submit: Callable[[UUID], Awaitable[None]]) -> None:
        self._submit = submit
        self._tasks: set[asyncio.Task[None]] = set()

    async def dispatch(self, workflow_id: UUID) -> None:
        task = asyncio.create_task(self._submit(workflow_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        if self._tasks:
            await asyncio.gather(*tuple(self._tasks), return_exceptions=True)
