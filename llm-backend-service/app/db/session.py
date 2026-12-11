"""异步 SQLAlchemy 引擎和请求级 Session 工厂。"""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings

settings = get_settings()
# Engine/连接池是进程级对象；每个 HTTP 请求只创建轻量级 AsyncSession。
engine = create_async_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    connect_args={"timeout": settings.db_connect_timeout_seconds},
)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖：提供请求级 Session，异常时确保回滚。"""

    async with SessionFactory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def close_database() -> None:
    """应用退出时释放数据库连接池。"""

    await engine.dispose()
