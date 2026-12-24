"""Tests of the eval harness itself; no LLM involved."""

import pytest
from pydantic_ai import (
    ModelRequest,
    ModelResponse,
    ModelRetry,
    TextPart,
    UserPromptPart,
)

from evals.cases import CASES, World, no_filler
from evals.fakes import FakeHome, FakeTodoist


def test_case_names_are_unique():
    names = [c.name for c in CASES]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_doing_nothing_silently_never_passes(case):
    world = World()
    case.setup(world)
    assert list(case.check(world))


def test_offer_is_reported_as_filler():
    assert list(no_filler(World(reply="Zrobione. Czy chcesz coś jeszcze?")))
    assert not list(no_filler(World(reply="Włączyłem lampki.")))


def test_home_controls_only_matching_available_devices():
    home = FakeHome()
    tools = home.toolset().tools
    tools["HassTurnOn"].function(area="salon", domain=["light"])
    assert [d.state for d in (home.salon, home.lampki, home.przedpokoj)] == [
        "on",
        "on",
        "off",
    ]
    with pytest.raises(ModelRetry, match="unavailable"):
        tools["HassTurnOn"].function(name="Światło w sypialni")
    with pytest.raises(ModelRetry, match="cannot be turned off"):
        tools["HassTurnOff"].function(name="Komputer")


@pytest.mark.asyncio
async def test_todoist_filters_and_closing_a_list():
    todoist = FakeTodoist()
    shopping = todoist.add("Lista zakupów", ["mleko"], due="dzisiaj")
    todoist.add("Umyć okna", due="jutro")

    async def find(query):
        page = await todoist.request("GET", "/tasks/filter", params={"query": query})
        return [t["content"] for t in page["results"]]

    assert await find("search: zakup") == ["Lista zakupów"]
    assert await find("today | tomorrow") == ["Lista zakupów", "Umyć okna"]
    assert await find("no date & #Inbox") == ["mleko"]
    await todoist.request("POST", f"/tasks/{shopping['id']}/close")
    assert [t["content"] for t in todoist.open()] == ["Umyć okna"]


def test_prompt_contains_thread_history():
    pytest.importorskip("claude_agent_sdk")
    from evals.claude_code import render_prompt

    history = [
        ModelRequest(parts=[UserPromptPart("dodaj okna")]),
        ModelResponse(parts=[TextPart("Dodałem.")]),
    ]
    current = ModelRequest(parts=[UserPromptPart(["na jutro"])])
    assert render_prompt([current]) == "na jutro"
    prompt = render_prompt([*history, current])
    assert "Użytkownik: dodaj okna\nHomar: Dodałem." in prompt
    assert prompt.endswith("na jutro")
