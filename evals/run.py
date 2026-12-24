"""Run Homar with a real LLM against a fake home and Todoist: `make eval`.

Never touches production: service credentials are replaced before Homar is imported.
"""

import argparse
import asyncio
import copy
import json
import os
import sys
import time
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path

# Set before importing Homar; load_dotenv() does not override existing variables.
for _name in (
    "HOME_ASSISTANT_TOKEN",
    "TODOIST_TOKEN",
    "GROCY_API_KEY",
    "DISCORD_TOKEN",
    "RUNPOD_API_KEY",
    "RUNPOD_ENDPOINT_ID",
    "LOGFIRE_TOKEN",
    "OPENAI_API_KEY",
):
    os.environ[_name] = "fake-for-evals"
os.environ["HOME_ASSISTANT_MCP_URL"] = "http://127.0.0.1:9/mcp"
os.environ["GROCY_URL"] = "http://127.0.0.1:9"

from loguru import logger
from pydantic_ai import ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.capabilities import Capability

import src.homar as homar_module
from evals.cases import CASES, Case, World, no_filler
from evals.claude_code import ClaudeCodeSession, RateLimited
from src.models.schemas import MyDeps

todoist_module = sys.modules["src.capabilities.todoist"]
home_module = sys.modules["src.capabilities.home_assistant"]

MODELS = {
    "haiku": "claude-haiku-5-5",
    "sonnet": "claude-sonnet-5-6",
    "opus": "claude-opus-5-6",
}
RESULTS_DIR = Path(__file__).parent / "results"

_world: ContextVar[World] = ContextVar("world")


class FakeScheduler:
    """Records scheduled messages instead of sending them."""

    async def schedule_message(self, message, thread_id, delay_seconds, send_callback):
        _world.get().scheduled.append((message, delay_seconds))
        return f"delayed_{len(_world.get().scheduled)}"

    async def schedule_message_at(
        self, message, thread_id, scheduled_time, send_callback
    ):
        delay = (scheduled_time - datetime.now(scheduled_time.tzinfo)).total_seconds()
        return await self.schedule_message(message, thread_id, delay, send_callback)

    def get_default_timezone(self):
        return homar_module.TIMEZONE

    def get_scheduled_messages(self):
        return []

    def cancel_message(self, message_id):
        return False


async def _todoist_request(method, path, **kwargs):
    return await _world.get().todoist.request(method, path, **kwargs)


def install_fakes() -> None:
    todoist_module._request = _todoist_request
    homar_module.get_scheduler = FakeScheduler


def fake_capabilities(world: World) -> list[Capability]:
    """Homar's own prompts and Todoist tools, with Home Assistant swapped for the fake one.

    Everything is loaded upfront: the Claude Code bridge needs a constant tool list.
    """
    todoist = copy.copy(todoist_module.todoist)
    todoist.defer_loading = False
    home = Capability(
        id="home_assistant",
        description=home_module.home_assistant.description,
        instructions=[
            home_module.HOME_ASSISTANT_INSTRUCTIONS,
            f"Aktualny stan domu:\n{world.home.describe()}",
        ],
        toolsets=[world.home.toolset()],
    )
    return [home, todoist]


async def run_trial(case: Case, model: str, effort: str) -> dict:
    world = World()
    case.setup(world)
    _world.set(world)

    async def notify(message: str) -> bool:
        world.notifications.append(message)
        return True

    async def send(message: str, thread_id: int) -> None: ...

    deps = MyDeps(
        thread_id=1,
        username="Tester",
        send_message_callback=send,
        send_notification_callback=notify,
    )
    history = []
    for user, homar in case.history:
        history.append(ModelRequest(parts=[UserPromptPart(user)]))
        history.append(ModelResponse(parts=[TextPart(homar)]))

    session = ClaudeCodeSession(model, effort)
    started = time.monotonic()
    calls: list[str] = []
    try:
        result = await homar_module.homar.run(
            case.message,
            message_history=history,
            deps=deps,
            model=session.model(),
            capabilities=fake_capabilities(world),
        )
        world.reply = str(result.output)
        calls = [
            f"{part.tool_name}({part.args_as_json_str()})"
            for message in result.new_messages()
            for part in message.parts
            if part.part_kind == "tool-call"
        ]
        problems = list(case.check(world))
        if case.decisive:
            problems += no_filler(world)
        error = False
    except RateLimited:
        raise
    except Exception as e:
        problems, error = [f"{type(e).__name__}: {e}"], True
    finally:
        await session.close()
    return {
        "case": case.name,
        "message": case.message,
        "passed": not problems,
        "error": error,
        "problems": problems,
        "reply": world.reply,
        "calls": calls,
        "seconds": round(time.monotonic() - started, 1),
        "api_price_usd": session.result.total_cost_usd if session.result else None,
    }


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="haiku", help="haiku, sonnet, opus or an ID")
    parser.add_argument("--effort", default="low")
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=3, help="trials run at once")
    parser.add_argument("--case", default="", help="only cases containing this text")
    args = parser.parse_args()

    logger.remove()
    install_fakes()
    model = MODELS.get(args.model, args.model)
    cases = [c for c in CASES if args.case in c.name]
    if not cases:
        parser.error(f"no case contains '{args.case}'")
    slots = asyncio.Semaphore(args.jobs)

    async def limited(case: Case) -> dict:
        async with slots:
            return await run_trial(case, model, args.effort)

    started = time.monotonic()
    try:
        async with asyncio.TaskGroup() as group:
            tasks = [
                group.create_task(limited(c)) for c in cases for _ in range(args.trials)
            ]
    except* RateLimited as e:
        raise SystemExit(f"Przerwano: {e.exceptions[0]}") from None
    results = [t.result() for t in tasks]

    for case in cases:
        trials = [r for r in results if r["case"] == case.name]
        passed = sum(r["passed"] for r in trials)
        print(
            f"{'OK ' if passed == len(trials) else 'ŹLE'} {passed}/{len(trials)} {case.name}"
        )
        for r in trials:
            if not r["passed"]:
                print(f"      {'; '.join(r['problems'])}\n      > {r['reply'][:300]}")

    passed = sum(r["passed"] for r in results)
    price = sum(r["api_price_usd"] or 0 for r in results)
    print(
        f"\n{model} ({args.effort}): {passed}/{len(results)} prób, "
        f"{time.monotonic() - started:.0f} s, równowartość w API: ${price:.3f}"
    )
    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{model}.json"
    path.write_text(json.dumps(results, ensure_ascii=False, indent=2))
    print(f"Szczegóły: {path}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
