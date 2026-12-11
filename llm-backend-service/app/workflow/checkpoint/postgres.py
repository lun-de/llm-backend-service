"""官方 LangGraph PostgreSQL Checkpointer 的生命周期适配器。"""

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool


class PostgresWorkflowCheckpointer:
    """持有独立 psycopg 连接池；只在部署或启动阶段执行 setup。"""

    def __init__(self, database_url: str, *, min_size: int = 1, max_size: int = 5) -> None:
        if not database_url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Checkpoint URL must use the psycopg PostgreSQL scheme")
        self._pool = AsyncConnectionPool(
            conninfo=database_url,
            min_size=min_size,
            max_size=max_size,
            open=False,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        )
        self._saver: AsyncPostgresSaver | None = None

    @property
    def saver(self) -> AsyncPostgresSaver:
        if self._saver is None:
            raise RuntimeError("PostgreSQL Checkpointer has not been set up")
        return self._saver

    async def setup(self) -> None:
        await self._pool.open(wait=True)
        # 3.2.x 会捕获当前 event loop，因此必须在异步启动阶段构造。
        self._saver = AsyncPostgresSaver(self._pool)
        await self._saver.setup()

    async def close(self) -> None:
        await self._pool.close()
