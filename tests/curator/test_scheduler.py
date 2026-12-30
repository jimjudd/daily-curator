# ABOUTME: Tests for the daily scheduler: next-run calculation, timed runs, early wake-up and retries.
# ABOUTME: Timing tests use a real 50 ms wait against an injected clock.
import asyncio
import datetime as dt

import pytest

from curator.manager import CuratorError
import curator.scheduler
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


async def test_a_conflict_is_not_retried():
    calls = []

    async def change():
        calls.append(1)
        raise CuratorError("No artwork is allowed by the current settings", status=409)

    scheduler = Scheduler(change, change_time=lambda: dt.time(7, 0), now=dt.datetime.now, attempts=4, retry_delay=0)
    await scheduler.change_now()
    assert len(calls) == 1


async def test_a_server_side_failure_is_retried():
    calls = []

    async def change():
        calls.append(1)
        raise CuratorError("catalogue down", status=503)

    scheduler = Scheduler(change, change_time=lambda: dt.time(7, 0), now=dt.datetime.now, attempts=3, retry_delay=0)
    await scheduler.change_now()
    assert len(calls) == 3


async def test_the_loop_survives_a_failing_change_time():
    clock = [dt.datetime(2027, 1, 15, 6, 59, 59, 950000)]
    outcomes = [RuntimeError("bad time"), dt.time(7, 0)]
    calls = []

    def change_time():
        outcome = outcomes.pop(0) if outcomes else dt.time(7, 0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def change():
        calls.append(1)
        clock[0] = dt.datetime(2027, 1, 15, 7, 0, 1)

    scheduler = Scheduler(change, change_time=change_time, now=lambda: clock[0], error_delay=0)
    task = asyncio.create_task(scheduler.run())
    await asyncio.sleep(0.3)
    assert not task.done()
    task.cancel()
    assert len(calls) == 1


async def test_the_wait_follows_the_wall_clock_when_it_jumps(monkeypatch):
    monkeypatch.setattr(curator.scheduler, "MAX_SLEEP", 0.05)
    start = dt.datetime(2027, 1, 15, 6, 0)
    readings = iter([start, start])  # the first two readings: scheduling, then the first wait
    calls = []

    def now():
        return next(readings, dt.datetime(2027, 1, 15, 8, 0))  # then the clock has jumped past 07:00

    async def change():
        calls.append(1)

    scheduler = Scheduler(change, change_time=lambda: dt.time(6, 0, 0, 300000), now=now)
    started = asyncio.get_running_loop().time()
    assert await scheduler._wait_until(dt.datetime(2027, 1, 15, 6, 0, 0, 300000)) is True
    assert asyncio.get_running_loop().time() - started < 0.2


async def test_a_reschedule_still_interrupts_a_chunked_wait(monkeypatch):
    monkeypatch.setattr(curator.scheduler, "MAX_SLEEP", 0.05)
    start = dt.datetime(2027, 1, 15, 6, 0)
    scheduler = Scheduler(lambda: None, change_time=lambda: dt.time(7, 0), now=lambda: start)
    waiting = asyncio.create_task(scheduler._wait_until(dt.datetime(2027, 1, 15, 7, 0)))
    await asyncio.sleep(0.1)
    scheduler.reschedule()
    assert await asyncio.wait_for(waiting, 1) is False


async def test_a_retry_is_skipped_when_something_changed_since_the_change_started():
    started = dt.datetime(2027, 1, 15, 7, 0)
    asked = []
    calls = []

    async def change():
        calls.append(1)
        raise CuratorError("TV off")

    def changed_since(moment):
        asked.append(moment)
        return True

    scheduler = Scheduler(
        change, change_time=lambda: dt.time(7, 0), now=lambda: started, attempts=4, retry_delay=0, changed_since=changed_since
    )
    await scheduler.change_now()
    assert len(calls) == 1
    assert asked == [started]


async def test_a_retry_goes_ahead_when_nothing_changed_since_the_change_started():
    started = dt.datetime(2027, 1, 15, 7, 0)
    asked = []
    calls = []

    async def change():
        calls.append(1)
        raise CuratorError("TV off")

    def changed_since(moment):
        asked.append(moment)
        return False

    scheduler = Scheduler(
        change, change_time=lambda: dt.time(7, 0), now=lambda: started, attempts=3, retry_delay=0, changed_since=changed_since
    )
    await scheduler.change_now()
    assert len(calls) == 3
    assert asked == [started, started]  # asked before each retry, not before the first attempt


async def test_the_missed_change_is_made_once_at_start_and_then_the_scheduler_waits():
    clock = dt.datetime(2027, 1, 15, 9, 0)  # after the change time
    calls = []

    async def change():
        calls.append(1)

    scheduler = Scheduler(change, change_time=lambda: dt.time(7, 0), now=lambda: clock, catch_up_due=lambda: True)
    task = asyncio.create_task(scheduler.run())
    await asyncio.sleep(0.2)
    task.cancel()
    assert len(calls) == 1


async def test_no_catch_up_is_made_when_none_is_due():
    clock = dt.datetime(2027, 1, 15, 9, 0)
    calls = []

    async def change():
        calls.append(1)

    scheduler = Scheduler(change, change_time=lambda: dt.time(7, 0), now=lambda: clock, catch_up_due=lambda: False)
    task = asyncio.create_task(scheduler.run())
    await asyncio.sleep(0.2)
    task.cancel()
    assert calls == []
