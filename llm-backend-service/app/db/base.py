"""SQLAlchemy 声明式基类与所有数据模型共享的字段 Mixin。"""

from datetime import UTC, datetime

from sqlalchemy import DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """所有 ORM 模型的统一元数据入口，Alembic 也从这里读取表定义。"""

    pass


def utc_now() -> datetime:
    """生成带 UTC 时区的高精度时间，保证高频消息写入时排序稳定。"""

    return datetime.now(UTC)


class TimestampMixin:
    """为 ORM 模型提供创建时间；数据库默认值用于非应用写入兜底。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )
