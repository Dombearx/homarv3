"""Commands Homar runs later or regularly. They are executed by `src/scheduler.py`."""

import re
import time
from datetime import datetime
from typing import Literal

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.capabilities import Capability

from src.models.schemas import MyDeps, UserType
from src.scheduler import TIMEZONE, next_occurrence
from src.store import Job

MAX_DELAY_SECONDS = 366 * 86400
WEEKDAYS = ["pn", "wt", "śr", "cz", "pt", "sb", "nd"]
Weekday = Literal["pn", "wt", "śr", "cz", "pt", "sb", "nd"]

SCHEDULING_INSTRUCTIONS = """
Planowanie poleceń:
- "Za godzinę", "o 22:00", "w piątek rano" to `schedule_once`; "codziennie", "w dni robocze", "co niedzielę" to `schedule_recurring`.
- Zanim coś zaplanujesz, upewnij się, że masz narzędzie, które to wykona. Jeśli nie masz, odmów od razu i niczego nie planuj.
- `command` zapisz tak, żeby był zrozumiały bez tej rozmowy, np. "Zgaś światło w salonie" albo "Przypomnij o wyjęciu prania".
- Zadania do zrobienia przez użytkownika z terminem ("dodaj zadanie", "muszę jutro...") należą do Todoist, jeśli masz do niego dostęp. Planuj to, co masz zrobić Ty, oraz krótkie przypomnienia typu "przypomnij mi za 20 minut".
"""

scheduling = Capability(id="scheduling", instructions=SCHEDULING_INSTRUCTIONS)


def _add(ctx: RunContext[MyDeps], command: str, **when) -> str:
    deps = ctx.deps
    if deps.store is None or deps.thread_id is None:
        return "Błąd: planowanie jest niedostępne w tej rozmowie."
    if deps.is_scheduled_run:
        return (
            "Błąd: zaplanowane polecenie nie może planować kolejnych. Wykonaj je teraz."
        )
    job = Job(
        command=command,
        thread_id=deps.thread_id,
        user_id=deps.user_id,
        username=deps.username,
        user_type=deps.user_type,
        **when,
    )
    job.id = deps.store.add_job(job)
    return f"Zaplanowano: {describe(job)}"


def describe(job: Job) -> str:
    if job.time_of_day:
        days = ", ".join(WEEKDAYS[d - 1] for d in job.weekdays or []) or "codziennie"
        when = f"{days} o {job.time_of_day}"
    else:
        when = datetime.fromtimestamp(job.next_run, TIMEZONE).strftime("%Y-%m-%d %H:%M")
    return f"[{job.id}] {when}: {job.command}"


@scheduling.tool(retries=2)
async def schedule_once(
    ctx: RunContext[MyDeps],
    command: str,
    delay_minutes: float | None = None,
    at: str | None = None,
) -> str:
    """Run a command once, later. Give either `delay_minutes` or `at`.

    Args:
        command: Self-contained command to run then, in Polish.
        delay_minutes: Minutes from now, e.g. 90 for "za półtorej godziny".
        at: Local date and time, "YYYY-MM-DD HH:MM".
    """
    now = time.time()
    if (delay_minutes is None) == (at is None):
        raise ModelRetry("Give exactly one of delay_minutes and at.")
    if at is not None:
        try:
            moment = datetime.fromisoformat(at)
        except ValueError:
            raise ModelRetry("`at` must look like 2026-01-31 18:30.") from None
        next_run = (
            moment if moment.tzinfo else moment.replace(tzinfo=TIMEZONE)
        ).timestamp()
    else:
        next_run = now + delay_minutes * 60
    if next_run <= now:
        raise ModelRetry("This moment has already passed.")
    if next_run - now > MAX_DELAY_SECONDS:
        raise ModelRetry("Commands can be scheduled at most a year ahead.")
    return _add(ctx, command, next_run=next_run)


@scheduling.tool(retries=2)
async def schedule_recurring(
    ctx: RunContext[MyDeps],
    command: str,
    time_of_day: str,
    weekdays: list[Weekday] | None = None,
) -> str:
    """Run a command regularly at the same local time.

    Args:
        command: Self-contained command to run each time, in Polish.
        time_of_day: "HH:MM", e.g. "22:00".
        weekdays: Days to run on; omit for every day.
    """
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time_of_day):
        raise ModelRetry("`time_of_day` must look like 07:30.")
    days = sorted({WEEKDAYS.index(d) + 1 for d in weekdays}) if weekdays else None
    return _add(
        ctx,
        command,
        next_run=next_occurrence(time_of_day, days, time.time()),
        time_of_day=time_of_day,
        weekdays=days,
    )


def _visible_jobs(deps: MyDeps) -> list[Job]:
    """Guests see and cancel only what they scheduled themselves."""
    jobs = deps.store.jobs() if deps.store else []
    if deps.user_type == UserType.GUEST:
        return [j for j in jobs if deps.user_id and j.user_id == deps.user_id]
    return jobs


@scheduling.tool
async def list_scheduled(ctx: RunContext[MyDeps]) -> str:
    """List scheduled and recurring commands with their IDs."""
    jobs = _visible_jobs(ctx.deps)
    return (
        "\n".join(
            f"{describe(j)} (zlecił(a): {j.username or 'nieznany'})" for j in jobs
        )
        or "Nic nie jest zaplanowane."
    )


@scheduling.tool
async def cancel_scheduled(ctx: RunContext[MyDeps], job_id: int) -> str:
    """Cancel a scheduled or recurring command.

    Args:
        job_id: ID from `list_scheduled`.
    """
    job = next((j for j in _visible_jobs(ctx.deps) if j.id == job_id), None)
    if job is None:
        return f"Nie ma zaplanowanego polecenia {job_id}. Sprawdź `list_scheduled`."
    ctx.deps.store.delete_job(job_id)
    return f"Anulowano: {describe(job)}"
