# ABOUTME: Tests for the daily scheduler: next-run calculation, timed runs, early wake-up and retries.
# ABOUTME: Timing tests use a real 50 ms wait against an injected clock.
import asyncio
import datetime as dt

import pytest

from curator.manager import CuratorError
from curator.scheduler import Scheduler, next_run


def test_next_run_is_later_today_when_the_time_has_not_passed():
    assert next_run(dt.datetime(2027, 1, 15, 6, 0), dt.time(7, 0)) == dt.datetime(2027, 1, 15, 7, 0)


@pytest.mark.parametrize("now", [dt.datetime(2027, 1, 15, 7, 0), dt.datetime(2027, 1, 15, 23, 59)])
def test_next_run_is_tomorrow_once_the_time_has_passed(now):
    assert next_run(now, dt.time(7, 0)) == dt.datetime(2027, 1, 16, 7, 0)


async def test_the_change_runs_at_the_set_time():
    clock = [dt.datetime(2027, 1, 15, 6, 59, 59, 950000)]  # 50 ms before 07:00
    calls = []

    async def change():
        calls.append(clock[0])
        clock[0] = dt.datetime(2027, 1, 15, 7, 0, 1)  # time moves on, so the next run is tomorrow

    scheduler = Scheduler(change, change_time=lambda: dt.time(7, 0), now=lambda: clock[0])
    task = asyncio.create_task(scheduler.run())
    await asyncio.sleep(0.3)
    task.cancel()
    assert len(calls) == 1


async def test_a_new_change_time_takes_effect_at_once():
    clock = [dt.datetime(2027, 1, 15, 6, 0)]
    change_time = [dt.time(8, 0)]
    calls = []

    async def change():
        calls.append(1)
        clock[0] = dt.datetime(2027, 1, 15, 6, 0, 1)

    scheduler = Scheduler(change, change_time=lambda: change_time[0], now=lambda: clock[0])
    task = asyncio.create_task(scheduler.run())
    await asyncio.sleep(0.05)
    assert calls == []  # two hours to go
    change_time[0] = dt.time(6, 0, 0, 50000)  # 50 ms from now
    scheduler.reschedule()
    await asyncio.sleep(0.3)
    task.cancel()
    assert len(calls) == 1


async def test_a_failed_change_is_retried():
    outcomes = [CuratorError("TV off"), CuratorError("TV off"), None]
    calls = []

    async def change():
        calls.append(1)
        outcome = outcomes.pop(0)
        if outcome:
            raise outcome

    scheduler = Scheduler(change, change_time=lambda: dt.time(7, 0), now=dt.datetime.now, attempts=4, retry_delay=0)
    await scheduler.change_now()
    assert len(calls) == 3


async def test_the_scheduler_gives_up_after_its_attempts_without_raising():
    calls = []

    async def change():
        calls.append(1)
        raise CuratorError("TV off")

    scheduler = Scheduler(change, change_time=lambda: dt.time(7, 0), now=dt.datetime.now, attempts=3, retry_delay=0)
    await scheduler.change_now()
    assert len(calls) == 3


async def test_an_unexpected_error_does_not_stop_the_scheduler():
    async def change():
        raise RuntimeError("bug")

    scheduler = Scheduler(change, change_time=lambda: dt.time(7, 0), now=dt.datetime.now, attempts=3, retry_delay=0)
    await scheduler.change_now()  # logged, not raised
