"""Runs scheduled commands when they are due. Jobs live in the store, so they survive restarts."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from loguru import logger

from src.store import Job, Store

TIMEZONE = ZoneInfo("Europe/Warsaw")
# A command this late is reported instead of executed: turning the lights off in the morning
# because Homar was down in the evening would only do harm.
GRACE_SECONDS = 15 * 60
RETRY_SECONDS = 60


class DeliveryError(Exception):
    """The thread could not be reached, so the command has not been started."""


# (job, missed): `missed` means only tell the user, don't execute
RunJob = Callable[[Job, bool], Awaitable[None]]


def next_occurrence(
    time_of_day: str, weekdays: list[int] | None, after: float
) -> float:
    """First moment after `after` with this local time, on one of the ISO weekdays."""
    hour, minute = map(int, time_of_day.split(":"))
    start = datetime.fromtimestamp(after, TIMEZONE)
    for offset in range(9):
        day = start.date() + timedelta(days=offset)
        candidate = datetime(
            day.year, day.month, day.day, hour, minute, tzinfo=TIMEZONE
        ).timestamp()
        if candidate > after and (not weekdays or day.isoweekday() in weekdays):
            return candidate
    raise ValueError(f"No weekday matches {weekdays}")


class Scheduler:
    def __init__(self, store: Store, run_job: RunJob, poll_seconds: float = 1.0):
        self._store = store
        self._run_job = run_job
        self._poll_seconds = poll_seconds
        self._loop_task: asyncio.Task | None = None
        self._running: set[asyncio.Task] = set()

    def start(self) -> None:
        """Safe to call again: Discord reports being ready after every reconnect."""
        if self._loop_task is None:
            self._loop_task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while True:
            try:
                self.start_due_jobs()
            except Exception as e:
                logger.exception(f"Scheduler error: {e}")
            await asyncio.sleep(self._poll_seconds)

    def start_due_jobs(self) -> None:
        now = time.time()
        for job in self._store.jobs(due_before=now):
            # Moved before running: a crash must not repeat an action
            if job.time_of_day:
                self._store.move_job(
                    job.id, next_occurrence(job.time_of_day, job.weekdays, now)
                )
            else:
                self._store.delete_job(job.id)
            task = asyncio.create_task(self._execute(job))
            self._running.add(task)
            task.add_done_callback(self._running.discard)

    async def _execute(self, job: Job) -> None:
        while True:
            missed = time.time() - job.next_run > GRACE_SECONDS
            try:
                await self._run_job(job, missed)
                return
            except DeliveryError as e:
                logger.warning(f"Job {job.id} not delivered, retrying: {e}")
                await asyncio.sleep(RETRY_SECONDS)
            except Exception as e:
                logger.exception(f"Job {job.id} failed: {e}")
                return
