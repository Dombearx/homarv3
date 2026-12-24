"""Tests of scheduled commands: the tools, the store and the scheduler."""

import asyncio
import time
from datetime import datetime
from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry

from src.capabilities.scheduling import (
    cancel_scheduled,
    list_scheduled,
    schedule_once,
    schedule_recurring,
)
from src.models.schemas import MyDeps, UserType
from src.scheduler import (
    GRACE_SECONDS,
    TIMEZONE,
    DeliveryError,
    Scheduler,
    next_occurrence,
)
from src.store import Job, Store


def ts(text: str) -> float:
    return datetime.fromisoformat(text).replace(tzinfo=TIMEZONE).timestamp()


def context(store: Store, user_id="1", user_type=UserType.DEFAULT, **kwargs):
    return SimpleNamespace(
        deps=MyDeps(
            store=store, thread_id=7, user_id=user_id, user_type=user_type, **kwargs
        )
    )


@pytest.mark.parametrize(
    "time_of_day, weekdays, after, expected",
    [
        ("22:00", None, "2026-12-24 21:00", "2026-12-24 22:00"),
        ("22:00", None, "2026-12-24 22:00", "2026-12-25 22:00"),
        # 2026-12-24 is a Thursday
        ("07:30", [1], "2026-12-24 12:00", "2026-12-28 07:30"),
        ("07:30", [4], "2026-12-24 12:00", "2026-12-31 07:30"),
        # Local time stays the same across the change to summer time
        ("08:00", None, "2027-03-27 09:00", "2027-03-28 08:00"),
    ],
)
def test_next_occurrence(time_of_day, weekdays, after, expected):
    assert next_occurrence(time_of_day, weekdays, ts(after)) == ts(expected)


@pytest.mark.asyncio
class TestTools:
    async def test_once_after_delay(self):
        store = Store(":memory:")
        await schedule_once(context(store), "Zgaś światło", delay_minutes=90)
        (job,) = store.jobs()
        assert job.next_run == pytest.approx(time.time() + 5400, abs=5)
        assert (job.user_id, job.thread_id, job.time_of_day) == ("1", 7, None)

    async def test_once_rejects_bad_moments(self):
        ctx = context(Store(":memory:"))
        for when in (
            {},
            {"at": "2020-01-01 10:00"},
            {"at": "jutro"},
            {"delay_minutes": 5, "at": "2030-01-01 10:00"},
            {"delay_minutes": 60 * 24 * 400},
        ):
            with pytest.raises(ModelRetry):
                await schedule_once(ctx, "x", **when)

    async def test_recurring(self):
        store = Store(":memory:")
        reply = await schedule_recurring(
            context(store), "Zgaś światła", "22:00", ["pt", "pn"]
        )
        assert "pn, pt o 22:00" in reply
        assert store.jobs()[0].weekdays == [1, 5]
        with pytest.raises(ModelRetry):
            await schedule_recurring(context(store), "x", "25:00")

    async def test_scheduled_command_cannot_schedule(self):
        store = Store(":memory:")
        ctx = context(store, is_scheduled_run=True)
        assert "Błąd" in await schedule_once(ctx, "x", delay_minutes=1)
        assert store.jobs() == []

    async def test_guest_sees_and_cancels_only_own_jobs(self):
        store = Store(":memory:")
        await schedule_once(context(store), "domownika", delay_minutes=5)
        guest = context(store, user_id="2", user_type=UserType.GUEST)
        await schedule_once(guest, "gościa", delay_minutes=5)
        household_job, guest_job = store.jobs()

        listed = await list_scheduled(guest)
        assert "gościa" in listed and "domownika" not in listed
        assert "Nie ma" in await cancel_scheduled(guest, household_job.id)
        assert "Anulowano" in await cancel_scheduled(guest, guest_job.id)
        assert [j.command for j in store.jobs()] == ["domownika"]
        assert guest_job.user_type == UserType.GUEST


def job(**kwargs) -> Job:
    defaults = {
        "command": "x",
        "next_run": time.time() - 1,
        "thread_id": 7,
        "user_type": "guest",
    }
    return Job(**(defaults | kwargs))


async def run_due(store: Store, callback) -> None:
    scheduler = Scheduler(store, callback)
    scheduler.start_due_jobs()
    await asyncio.gather(*scheduler._running)


@pytest.mark.asyncio
class TestScheduler:
    async def test_jobs_survive_restart_and_run_once(self, tmp_path):
        path = tmp_path / "homar.db"
        Store(path).add_job(job())
        Store(path).add_job(job(command="później", next_run=time.time() + 1000))
        done = []

        async def callback(job, missed):
            done.append((job.command, job.user_type, missed))

        store = Store(path)
        await run_due(store, callback)
        await run_due(store, callback)
        assert done == [("x", "guest", False)]
        assert [j.command for j in store.jobs()] == ["później"]

    async def test_recurring_job_moves_to_next_time(self):
        store = Store(":memory:")
        store.add_job(job(time_of_day="22:00"))

        async def callback(job, missed): ...

        await run_due(store, callback)
        (moved,) = store.jobs()
        assert moved.next_run > time.time()

    async def test_very_late_job_is_reported_as_missed(self):
        store = Store(":memory:")
        store.add_job(job(next_run=time.time() - GRACE_SECONDS - 5))
        missed_flags = []

        async def callback(job, missed):
            missed_flags.append(missed)

        await run_due(store, callback)
        assert missed_flags == [True]

    async def test_retries_only_when_not_delivered(self, monkeypatch):
        monkeypatch.setattr("src.scheduler.RETRY_SECONDS", 0)
        store = Store(":memory:")
        store.add_job(job())
        store.add_job(job(command="wadliwe"))
        attempts = []

        async def callback(job, missed):
            attempts.append(job.command)
            if job.command == "wadliwe":
                raise ValueError("already started, must not repeat")
            if attempts.count("x") < 3:
                raise DeliveryError("Discord is down")

        await run_due(store, callback)
        assert attempts.count("x") == 3
        assert attempts.count("wadliwe") == 1

    async def test_start_twice_runs_one_loop(self):
        async def callback(job, missed): ...

        scheduler = Scheduler(Store(":memory:"), callback)
        scheduler.start()
        task = scheduler._loop_task
        scheduler.start()
        assert scheduler._loop_task is task
        task.cancel()
