# ABOUTME: Runs the daily change at the configured local time and retries when the TV is not reachable.
# ABOUTME: Sleeps until the next run and wakes early when the change time is edited.
from __future__ import annotations

import asyncio
import datetime as dt
import logging
from collections.abc import Awaitable, Callable

from curator.manager import CuratorError

log = logging.getLogger("docent.curator")

DEFAULT_ATTEMPTS = 4
DEFAULT_RETRY_DELAY = 30 * 60.0  # seconds; four tries span about two hours, long enough for a TV that is off


def next_run(now: dt.datetime, change_time: dt.time) -> dt.datetime:
    """The next moment the change is due: today at ``change_time``, or tomorrow once that has passed."""
    candidate = dt.datetime.combine(now.date(), change_time)
    return candidate if candidate > now else candidate + dt.timedelta(days=1)


class Scheduler:
    def __init__(
        self,
        change: Callable[[], Awaitable[None]],
        *,
        change_time: Callable[[], dt.time],
        now: Callable[[], dt.datetime],
        attempts: int = DEFAULT_ATTEMPTS,
        retry_delay: float = DEFAULT_RETRY_DELAY,
    ) -> None:
        self._change = change
        self._change_time = change_time
        self._now = now
        self._attempts = attempts
        self._retry_delay = retry_delay
        self._wake = asyncio.Event()

    def reschedule(self) -> None:
        """Recompute the next run, after the change time was edited."""
        self._wake.set()

    async def run(self) -> None:
        while True:
            due = next_run(self._now(), self._change_time())
            if await self._wait_until(due):
                await self.change_now()

    async def _wait_until(self, due: dt.datetime) -> bool:
        """Sleep until ``due``; False if woken early by ``reschedule``."""
        delay = max((due - self._now()).total_seconds(), 0.0)
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=delay)
        except TimeoutError:
            return True
        self._wake.clear()
        return False

    async def change_now(self) -> None:
        """Run the change, trying again after a delay when it fails. Never raises."""
        for attempt in range(1, self._attempts + 1):
            try:
                await self._change()
                return
            except CuratorError as err:
                log.warning("Daily change failed (attempt %d of %d): %s", attempt, self._attempts, err)
                if attempt < self._attempts:
                    await asyncio.sleep(self._retry_delay)
            except Exception:
                log.exception("Daily change failed unexpectedly")
                return
