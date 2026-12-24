"""Tests of the thread history and of remembered facts."""

from types import SimpleNamespace

import pytest
from pydantic_ai import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from src.capabilities.memory import forget, known_facts, remember
from src.conversation import MAX_RESULT_CHARS, ThreadMessage, build_history, dump_run
from src.models.schemas import MyDeps
from src.store import Store


def run_messages():
    return [
        ModelRequest(parts=[UserPromptPart("dodaj okna")], instructions="tajne"),
        ModelResponse(
            parts=[
                ThinkingPart("hmm", id="rs_1"),
                ToolCallPart("load_capability", {"id": "x"}, "c0"),
                ToolCallPart("add_task", {"content": "Okna"}, "c1"),
                ToolCallPart("add_task", {"content": "bez wyniku"}, "c2"),
            ]
        ),
        ModelRequest(
            parts=[
                ToolReturnPart("load_capability", "instrukcje", "c0"),
                ToolReturnPart("add_task", "Dodano: [123] Okna" + "x" * 5000, "c1"),
            ]
        ),
        ModelResponse(parts=[TextPart("Dodałem.")]),
    ]


def kinds(history):
    return [p.part_kind for m in history for p in m.parts]


def test_history_contains_finished_tool_calls():
    store = Store(":memory:")
    store.save_run(1, dump_run(run_messages()), [2])
    history = build_history(
        [
            ThreadMessage(1, False, ["dodaj okna"]),
            ThreadMessage(2, True, ["Dodałem."]),
            ThreadMessage(3, False, ["coś starego"]),
            ThreadMessage(4, True, ["odpowiedź bez zapisu"]),
            ThreadMessage(5, True, []),
        ],
        store,
    )
    assert kinds(history) == [
        "user-prompt",
        "tool-call",
        "tool-return",
        "text",
        "user-prompt",
        "text",
    ]
    result = history[2].parts[0].content
    assert result.startswith("Dodano: [123]")
    assert len(result) < MAX_RESULT_CHARS + 50
    assert "tajne" not in str(history)


def test_guest_history_has_no_tool_results():
    store = Store(":memory:")
    store.save_run(1, dump_run(run_messages()), [2])
    messages = [
        ThreadMessage(1, False, ["dodaj okna"]),
        ThreadMessage(2, True, ["Dodałem."]),
    ]
    history = build_history(messages, store, with_tools=False)
    assert kinds(history) == ["user-prompt", "text"]


def test_old_runs_fall_back_to_text():
    store = Store(":memory:")
    messages = []
    for i in range(0, 40, 2):
        store.save_run(i + 1, dump_run(run_messages()), [i + 2])
        messages += [
            ThreadMessage(i + 1, False, ["dodaj okna"]),
            ThreadMessage(i + 2, True, ["Dodałem."]),
        ]
    history = build_history(messages, store)
    assert kinds(history).count("tool-call") == 15
    assert kinds(history).count("text") == 20


@pytest.mark.asyncio
async def test_personal_facts_are_private():
    store = Store(":memory:")
    ala = SimpleNamespace(deps=MyDeps(store=store, user_id="ala"))
    olek = SimpleNamespace(deps=MyDeps(store=store, user_id="olek"))
    await remember(ala, "Ala lubi ciepłe światło", whole_household=False)
    await remember(ala, "Śmieci odbierają w środę", whole_household=True)

    assert "ciepłe" in await known_facts(ala)
    seen_by_olek = await known_facts(olek)
    assert "Śmieci" in seen_by_olek and "ciepłe" not in seen_by_olek
    assert "Nie ma" in await forget(olek, 1)
    assert "Usunięto" in await forget(ala, 1)
    assert "ciepłe" not in await known_facts(ala)
