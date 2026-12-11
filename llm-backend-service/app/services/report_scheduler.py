"""按固定 Asia/Shanghai 时间触发值班日报。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)


class DailyReportScheduler:
    def __init__(self, *, timezone: str, hour: int, minute: int, send: Callable[[], Awaitable[None]]) -> None:
        self.zone = ZoneInfo(timezone)
        self.hour = hour
        self.minute = minute
        self.send = send
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="oncall-daily-report")

    async def close(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
        self._task = None

    async def _run(self) -> None:
        while True:
            now = datetime.now(self.zone)
            target = now.replace(hour=self.hour, minute=self.minute, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            await asyncio.sleep(max(1.0, (target - now).total_seconds()))
            try:
                await self.send()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("daily_oncall_report_failed")

