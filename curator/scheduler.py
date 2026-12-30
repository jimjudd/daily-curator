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
MAX_SLEEP = 60.0  # seconds; waits are cut into chunks so a clock step, DST change or suspend is noticed
DEFAULT_ERROR_DELAY = 60.0  # seconds to back off after the loop itself fails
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
        error_delay: float = DEFAULT_ERROR_DELAY,
    ) -> None:
        self._change = change
        self._change_time = change_time
        self._now = now
        self._attempts = attempts
        self._retry_delay = retry_delay
        self._error_delay = error_delay
        self._wake = asyncio.Event()

    def reschedule(self) -> None:
        """Recompute the next run, after the change time was edited."""
        self._wake.set()

    async def run(self) -> None:
        while True:
            try:
                due = next_run(self._now(), self._change_time())
                if await self._wait_until(due):
                    await self.change_now()
            except Exception:
                log.exception("The scheduler hit an error; trying again in %s seconds", self._error_delay)
                await asyncio.sleep(self._error_delay)

    async def _wait_until(self, due: dt.datetime) -> bool:
        """Sleep until ``due``; False if woken early by ``reschedule``.

        The wall clock is read again after every chunk of at most ``MAX_SLEEP`` seconds.
        """
        while True:
            if self._wake.is_set():
                self._wake.clear()
                return False
            remaining = (due - self._now()).total_seconds()
            if remaining <= 0:
                return True
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=min(remaining, MAX_SLEEP))
            except TimeoutError:
                if remaining <= MAX_SLEEP:
                    return True
                continue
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
                if err.status < 500:
                    return  # the settings or the request are at fault; trying again changes nothing
                if attempt < self._attempts:
                    await asyncio.sleep(self._retry_delay)
            except Exception:
                log.exception("Daily change failed unexpectedly")
                return
