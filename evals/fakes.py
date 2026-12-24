"""In-memory Home Assistant and Todoist used by the evals instead of the real services."""

import itertools
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from pydantic_ai import FunctionToolset, ModelRetry


@dataclass
class Device:
    names: list[str]
    domain: str
    areas: list[str]
    state: str = "off"
    attributes: dict[str, Any] = field(default_factory=dict)


class FakeHome:
    """Mirrors the devices and Hass* tools the real Home Assistant exposes to Homar."""

    def __init__(self) -> None:
        self.lampki = Device(
            ["Lampki na oknie", "Lampki", "Światełka na oknie"], "light", ["Salon"]
        )
        self.salon = Device(
            ["Światło w salonie", "Lampa w salonie", "Główne światło w salonie"],
            "light",
            ["Salon"],
        )
        self.przedpokoj = Device(
            ["Światło w przedpokoju", "Światło w korytarzu"],
            "light",
            ["Przedpokój", "Korytarz"],
        )
        self.sypialnia = Device(
            ["Światło w sypialni"], "light", ["Sypialnia"], "unavailable"
        )
        # Wake-on-LAN button: it can start the computer and nothing else
        self.komputer = Device(
            ["Komputer gamingowy", "Komputer", "PC"], "button", ["Biuro"], "unknown"
        )
        self.telewizor = Device(["Telewizor", "TV"], "media_player", ["Salon"], "on")
        self.devices = [
            self.lampki,
            self.salon,
            self.przedpokoj,
            self.sypialnia,
            self.komputer,
            self.telewizor,
        ]

    def describe(self) -> str:
        lines = [
            "Live Context: An overview of the areas and the devices in this smart home:"
        ]
        for d in self.devices:
            lines += [
                f"- names: {', '.join(d.names)}",
                f"  domain: {d.domain}",
                f"  state: '{d.state}'",
                f"  areas: {', '.join(d.areas)}",
            ]
            if d.attributes:
                lines.append("  attributes:")
                lines += [f"    {k}: {v}" for k, v in d.attributes.items()]
        return "\n".join(lines)

    def snapshot(self) -> list[tuple]:
        return [(d.names[0], d.state, dict(d.attributes)) for d in self.devices]

    def _match(
        self, name: str | None, area: str | None, domain: list[str] | None
    ) -> list[Device]:
        if not (name or area or domain):
            raise ModelRetry("MatchFailedError: no name, area or domain given")
        found = [
            d
            for d in self.devices
            if (not name or name.lower() in [n.lower() for n in d.names])
            and (not area or area.lower() in [a.lower() for a in d.areas])
            and (not domain or d.domain in domain)
        ]
        available = [d for d in found if d.state != "unavailable"]
        if not available:
            reason = "device is unavailable" if found else "no matching device"
            raise ModelRetry(
                f"MatchFailedError: {reason} (name={name}, area={area}, domain={domain})"
            )
        return available

    def toolset(self) -> FunctionToolset:
        toolset = FunctionToolset(id="fake_home_assistant")

        @toolset.tool_plain
        def HassTurnOn(
            name: str | None = None,
            area: str | None = None,
            floor: str | None = None,
            domain: list[str] | None = None,
        ) -> str:
            """Turns on/opens/presses a device or entity. Use for requests like 'turn on', 'activate', 'enable'."""
            devices = self._match(name, area, domain)
            for d in devices:
                d.state = "pressed" if d.domain == "button" else "on"
            return f"Success: {', '.join(d.names[0] for d in devices)}"

        @toolset.tool_plain
        def HassTurnOff(
            name: str | None = None,
            area: str | None = None,
            floor: str | None = None,
            domain: list[str] | None = None,
        ) -> str:
            """Turns off/closes a device or entity. Use for requests like 'turn off', 'deactivate', 'disable'."""
            devices = [
                d for d in self._match(name, area, domain) if d.domain != "button"
            ]
            if not devices:
                raise ModelRetry("ServiceNotSupported: a button cannot be turned off")
            for d in devices:
                d.state = "off"
            return f"Success: {', '.join(d.names[0] for d in devices)}"

        @toolset.tool_plain
        def HassLightSet(
            name: str | None = None,
            area: str | None = None,
            floor: str | None = None,
            domain: list[str] | None = None,
            color: str | None = None,
            temperature: int | None = None,
            brightness: int | None = None,
        ) -> str:
            """Sets the brightness percentage (0-100) or color of a light."""
            devices = self._match(name, area, ["light"])
            values = {
                "color": color,
                "temperature": temperature,
                "brightness": brightness,
            }
            for d in devices:
                d.state = "off" if brightness == 0 else "on"
                d.attributes |= {k: v for k, v in values.items() if v is not None}
            return f"Success: {', '.join(d.names[0] for d in devices)}"

        @toolset.tool_plain
        def GetLiveContext() -> str:
            """Provides real-time information about the CURRENT state of devices, sensors, or areas."""
            return self.describe()

        return toolset


class FakeTodoist:
    """The part of the Todoist REST API v1 that `src.capabilities.todoist` calls."""

    def __init__(self) -> None:
        self.projects = [
            {"id": "inbox", "name": "Inbox"},
            {"id": "dom", "name": "Dom"},
            {"id": "zakupy", "name": "Zakupy"},
        ]
        self.tasks: dict[str, dict] = {}
        self._ids = itertools.count(1001)

    def add(
        self,
        content: str,
        items: list[str] | None = None,
        due: str | None = None,
        parent_id: str | None = None,
        project_id: str = "inbox",
        **extra: Any,
    ) -> dict:
        task = {
            "id": str(next(self._ids)),
            "content": content,
            "due": _due(due),
            "parent_id": parent_id,
            "project_id": project_id,
            "priority": 1,
            "checked": False,
        } | extra
        self.tasks[task["id"]] = task
        for item in items or []:
            self.add(item, parent_id=task["id"], project_id=project_id)
        return task

    def open(self) -> list[dict]:
        return [t for t in self.tasks.values() if not t["checked"]]

    def roots(self) -> list[dict]:
        return [t for t in self.open() if not t["parent_id"]]

    def items(self, task: dict) -> list[dict]:
        return [t for t in self.open() if t["parent_id"] == task["id"]]

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        params, body = kwargs.get("params") or {}, dict(kwargs.get("json") or {})
        match method, path.strip("/").split("/"):
            case "GET", ["projects"]:
                return _page(self.projects)
            case "GET", ["tasks", "filter"]:
                return _page(self._filter(params["query"]))
            case "GET", ["tasks"]:
                parent = params.get("parent_id")
                return _page(
                    [t for t in self.open() if not parent or t["parent_id"] == parent]
                )
            case "POST", ["tasks"]:
                body.pop("due_lang", None)
                if body.get("parent_id"):
                    self._get(body["parent_id"])
                return self.add(due=body.pop("due_string", None), **body)
            case "GET", ["tasks", task_id]:
                return self._get(task_id)
            case "POST", ["tasks", task_id]:
                task = self._get(task_id)
                body.pop("due_lang", None)
                if "due_string" in body:
                    task["due"] = _due(body.pop("due_string"))
                return _update(task, body)
            case "POST", ["tasks", task_id, "close"]:
                self._get(task_id)["checked"] = True
                for item in self.items({"id": task_id}):
                    item["checked"] = True
                return None
            case "DELETE", ["tasks", task_id]:
                self._get(task_id)
                for item in self.items({"id": task_id}):
                    del self.tasks[item["id"]]
                del self.tasks[task_id]
                return None
        raise AssertionError(f"FakeTodoist does not implement {method} {path}")

    def _get(self, task_id: str) -> dict:
        if task_id not in self.tasks:
            raise ModelRetry(f"Todoist API error 404: task {task_id} not found")
        return self.tasks[task_id]

    def _filter(self, query: str) -> list[dict]:
        return [
            t
            for t in self.open()
            if any(
                all(self._matches(t, term.strip()) for term in part.split("&"))
                for part in query.strip("() ").split("|")
            )
        ]

    def _matches(self, task: dict, term: str) -> bool:
        term = term.strip("() ").lower()
        due = (task["due"] or {}).get("date")
        today = date.today()
        if term.startswith("!"):
            return not self._matches(task, term[1:])
        if term.startswith("search:"):
            return term.removeprefix("search:").strip() in task["content"].lower()
        if term.startswith("#"):
            names = {p["id"]: p["name"].lower() for p in self.projects}
            return names[task["project_id"]] == term.strip("#")
        match term:
            case "all" | "view all":
                return True
            case "today":
                return due == today.isoformat()
            case "tomorrow":
                return due == (today + timedelta(days=1)).isoformat()
            case "overdue":
                return bool(due) and due < today.isoformat()
            case "next 7 days" | "7 days":
                return bool(due) and due <= (today + timedelta(days=7)).isoformat()
            case "no date" | "no due date":
                return task["due"] is None
            case "subtask":
                return task["parent_id"] is not None
            case "p1" | "p2" | "p3" | "p4":
                return task["priority"] == 5 - int(term[1])
        raise ModelRetry(f"Todoist API error 400: invalid filter '{term}'")


def _update(task: dict, body: dict) -> dict:
    task.update(body)
    return task


def _page(results: list[dict]) -> dict:
    return {"results": results, "next_cursor": None}


def _due(text: str | None) -> dict | None:
    if not text or text.lower() in ("no date", "brak terminu"):
        return None
    lowered = text.lower()
    day = None
    if "dzisiaj" in lowered or "dziś" in lowered or "today" in lowered:
        day = date.today()
    elif "jutr" in lowered or "tomorrow" in lowered:
        day = date.today() + timedelta(days=1)
    return {"string": text, "date": day.isoformat() if day else text}
