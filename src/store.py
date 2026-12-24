"""Homar's own data in SQLite: scheduled commands, memories and past agent runs."""

import json
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "homar.db"
RUNS_KEPT_SECONDS = 30 * 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    command TEXT NOT NULL,
    next_run REAL NOT NULL,
    time_of_day TEXT,
    weekdays TEXT,
    thread_id INTEGER NOT NULL,
    user_id TEXT,
    username TEXT,
    user_type TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fact TEXT NOT NULL,
    user_id TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    trigger_message_id INTEGER PRIMARY KEY,
    messages TEXT NOT NULL,
    reply_ids TEXT NOT NULL,
    created REAL NOT NULL
);
"""


@dataclass
class Job:
    """A command to run later, with the permissions of whoever scheduled it."""

    command: str
    next_run: float  # Unix timestamp
    thread_id: int
    user_type: str
    user_id: str | None = None
    username: str | None = None
    # Set only for recurring jobs: "HH:MM" and ISO weekdays (1 = Monday)
    time_of_day: str | None = None
    weekdays: list[int] | None = None
    id: int | None = None


@dataclass
class Memory:
    id: int
    fact: str
    user_id: str | None  # None: shared by the whole household


@dataclass
class Run:
    messages: str  # JSON, see src/conversation.py
    reply_ids: list[int]


class Store:
    def __init__(self, path: str | Path | None = None):
        path = path or os.getenv("HOMAR_DB") or DEFAULT_PATH
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)

    # --- Jobs ---

    def add_job(self, job: Job) -> int:
        cursor = self._db.execute(
            "INSERT INTO jobs (command, next_run, time_of_day, weekdays, thread_id,"
            " user_id, username, user_type) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                job.command,
                job.next_run,
                job.time_of_day,
                json.dumps(job.weekdays) if job.weekdays else None,
                job.thread_id,
                job.user_id,
                job.username,
                job.user_type,
            ),
        )
        return cursor.lastrowid

    def jobs(self, due_before: float | None = None) -> list[Job]:
        rows = self._db.execute(
            "SELECT * FROM jobs WHERE ? IS NULL OR next_run <= ? ORDER BY next_run",
            (due_before, due_before),
        )
        return [
            Job(
                **{
                    **dict(row),
                    "weekdays": json.loads(row["weekdays"])
                    if row["weekdays"]
                    else None,
                }
            )
            for row in rows
        ]

    def move_job(self, job_id: int, next_run: float) -> None:
        self._db.execute(
            "UPDATE jobs SET next_run = ? WHERE id = ?", (next_run, job_id)
        )

    def delete_job(self, job_id: int) -> None:
        self._db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    # --- Memories ---

    def add_memory(self, fact: str, user_id: str | None) -> int:
        cursor = self._db.execute(
            "INSERT INTO memories (fact, user_id) VALUES (?, ?)", (fact, user_id)
        )
        return cursor.lastrowid

    def memories(self, user_id: str | None) -> list[Memory]:
        """Household facts and the given user's own; never another user's."""
        rows = self._db.execute(
            "SELECT * FROM memories WHERE user_id IS NULL OR user_id = ? ORDER BY id",
            (user_id,),
        )
        return [Memory(**dict(row)) for row in rows]

    def delete_memory(self, memory_id: int) -> None:
        self._db.execute("DELETE FROM memories WHERE id = ?", (memory_id,))

    # --- Runs ---

    def save_run(
        self, trigger_message_id: int, messages: str, reply_ids: list[int]
    ) -> None:
        now = time.time()
        self._db.execute(
            "INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?)",
            (trigger_message_id, messages, json.dumps(reply_ids), now),
        )
        self._db.execute(
            "DELETE FROM runs WHERE created < ?", (now - RUNS_KEPT_SECONDS,)
        )

    def runs(self, message_ids: list[int]) -> dict[int, Run]:
        marks = ",".join("?" * len(message_ids))
        rows = self._db.execute(
            f"SELECT * FROM runs WHERE trigger_message_id IN ({marks})", message_ids
        )
        return {
            row["trigger_message_id"]: Run(
                row["messages"], json.loads(row["reply_ids"])
            )
            for row in rows
        }
