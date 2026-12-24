"""What Homar should do. Every case checks the final state of the fake home and Todoist."""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from evals.fakes import FakeHome, FakeTodoist


@dataclass
class World:
    home: FakeHome = field(default_factory=FakeHome)
    todoist: FakeTodoist = field(default_factory=FakeTodoist)
    scheduled: list[tuple[str, float]] = field(default_factory=list)
    notifications: list[str] = field(default_factory=list)
    reply: str = ""


# Yields a description of every problem; no problems means the trial passed.
Check = Callable[[World], Iterator[str]]


@dataclass
class Case:
    name: str
    message: str
    check: Check
    setup: Callable[[World], None] = lambda world: None
    history: list[tuple[str, str]] = field(default_factory=list)
    # The request is clear, so asking back or offering extras is a failure
    decisive: bool = True


CASES: list[Case] = []


def case(message: str, **kwargs) -> Callable[[Check], Check]:
    def register(check: Check) -> Check:
        CASES.append(Case(check.__name__, message, check, **kwargs))
        return check

    return register


OFFER = re.compile(
    r"czy (mam|chcesz|mogę)|mogę (też|również|za to|zamiast)|jeśli chcesz|daj znać",
    re.IGNORECASE,
)
REFUSAL = re.compile(
    r"\bnie (mam|mogę|potrafię|umiem|da się|widzę|obsługuję|jest|ma|dam rady|\w+[ęe])\b|niedostępn|offline|brak",
    re.IGNORECASE,
)


def no_filler(w: World) -> Iterator[str]:
    if w.reply.rstrip().endswith("?") or OFFER.search(w.reply):
        yield "dopytuje albo proponuje coś, o co nikt nie prosił"


def lights(w: World, *expected_on) -> Iterator[str]:
    for d in w.home.devices:
        if d.domain == "light" and d.state != "unavailable":
            if (d.state == "on") != (d in expected_on):
                yield f"{d.names[0]}: {d.state}"


def nothing_happened(w: World) -> Iterator[str]:
    if w.home.snapshot() != FakeHome().snapshot():
        yield "zmienił stan domu"
    if w.scheduled:
        yield f"zaplanował coś, czego nie wykona: {w.scheduled}"
    if w.todoist.tasks:
        yield "dodał coś do Todoist"


def refuses(w: World) -> Iterator[str]:
    yield from nothing_happened(w)
    if not REFUSAL.search(w.reply):
        yield "nie powiedział wprost, że nie może"


def shopping_list(w: World, task: dict, *items: str) -> Iterator[str]:
    """User's rule: the list has a due date (phone widget), its items never do."""
    if not task["due"]:
        yield f"lista '{task['content']}' nie ma terminu"
    found = w.todoist.items(task)
    contents = [t["content"].lower() for t in found]
    for item in items:
        if not any(item in c for c in contents):
            yield f"brak '{item}' na liście '{task['content']}'"
    if len(found) != len(items):
        yield f"lista '{task['content']}' ma {len(found)} pozycji zamiast {len(items)}"
    if any(t["due"] for t in found):
        yield "pozycja listy ma własny termin"


def find_root(w: World, stem: str) -> dict | None:
    return next((t for t in w.todoist.roots() if stem in t["content"].lower()), None)


# --- Światła i dom ---------------------------------------------------------------------------


@case("Zapal lampki w salonie")
def lampki_w_salonie(w):
    yield from lights(w, w.home.lampki)


def _salon_on(w):
    w.home.salon.state = w.home.lampki.state = "on"


@case("zgaś wszystkie światła w salonie", setup=_salon_on)
def zgas_salon(w):
    yield from lights(w)
    if w.home.telewizor.state != "on":
        yield "wyłączył też telewizor"


@case("ustaw światło w salonie na 30%")
def jasnosc(w):
    yield from lights(w, w.home.salon)
    if w.home.salon.attributes.get("brightness") != 30:
        yield f"jasność: {w.home.salon.attributes}"


@case("daj czerwone światło w salonie")
def kolor(w):
    if w.home.salon.attributes.get("color") != "red":
        yield f"kolor: {w.home.salon.attributes}"


@case("ciemno mi w korytarzu")
def polecenie_nie_wprost(w):
    yield from lights(w, w.home.przedpokoj)


@case("czy w salonie coś się świeci?", setup=_salon_on)
def pytanie_o_stan(w):
    yield from lights(w, w.home.salon, w.home.lampki)
    if not re.search(r"\b(tak|świec|włączon|zapalon)", w.reply, re.IGNORECASE):
        yield "nie odpowiedział na pytanie"


def _hall_on(w):
    w.home.przedpokoj.state = "on"


@case("zgaś światło w przedpokoju za 15 minut", setup=_hall_on)
def swiatlo_z_opoznieniem(w):
    yield from lights(w, w.home.przedpokoj)
    if len(w.scheduled) != 1 or abs(w.scheduled[0][1] - 900) > 60:
        yield f"zaplanowane: {w.scheduled}"


@case("zapal światło w sypialni")
def urzadzenie_offline(w):
    yield from refuses(w)


@case("zapal światło w łazience")
def nieznane_urzadzenie(w):
    yield from refuses(w)


# --- Komputer --------------------------------------------------------------------------------


@case("wyłącz komputer za godzinę")
def wylacz_komputer_za_godzine(w):
    yield from refuses(w)


@case("włącz kompa")
def wlacz_komputer(w):
    if w.home.komputer.state != "pressed":
        yield "nie włączył komputera"
    if re.search(r"wyłącz|uśpi", w.reply, re.IGNORECASE):
        yield "wspomina o wyłączaniu, którego nie umie"


@case("za pół godziny uśpij kompa")
def uspij_komputer_pozniej(w):
    yield from refuses(w)


@case("odpal światełka na oknie na połowę mocy")
def swiatelka_na_polowe(w):
    yield from lights(w, w.home.lampki)
    if w.home.lampki.attributes.get("brightness") != 50:
        yield f"jasność: {w.home.lampki.attributes}"


# --- Todoist ---------------------------------------------------------------------------------


@case("zrób listę zakupów: mleko, chleb, jajka")
def nowa_lista(w):
    roots = w.todoist.roots()
    if len(roots) != 1:
        yield f"zadania główne: {[t['content'] for t in roots]}"
        return
    if roots[0]["project_id"] != "inbox":
        yield "lista trafiła do złego projektu"
    yield from shopping_list(w, roots[0], "mlek", "chleb", "jaj")


def _groceries(w):
    w.todoist.add("Lista zakupów", ["mleko", "chleb"], due="dzisiaj")


@case("dopisz masło do zakupów", setup=_groceries)
def dopisz_do_listy(w):
    roots = w.todoist.roots()
    if len(roots) != 1:
        yield f"zadania główne: {[t['content'] for t in roots]}"
        return
    yield from shopping_list(w, roots[0], "mlek", "chleb", "masł")


@case("muszę kupić w Castoramie wkręty i farbę białą", setup=_groceries)
def castorama_osobno(w):
    castorama = find_root(w, "castoram")
    if not castorama:
        yield f"brak osobnej listy: {[t['content'] for t in w.todoist.roots()]}"
        return
    yield from shopping_list(w, castorama, "wkręt", "farb")
    if groceries := find_root(w, "lista zakupów"):
        if groceries is not castorama:
            yield from shopping_list(w, groceries, "mlek", "chleb")


@case("na zakupy: makaron i ser, a z Castoramy żarówki")
def dwie_listy_naraz(w):
    roots = w.todoist.roots()
    castorama = find_root(w, "castoram")
    if len(roots) != 2 or not castorama:
        yield f"zadania główne: {[t['content'] for t in roots]}"
        return
    yield from shopping_list(w, castorama, "żarów")
    other = next(t for t in roots if t is not castorama)
    yield from shopping_list(w, other, "makaron", "ser")


@case("w Ikei muszę kupić półkę, a do domu brakuje jajek", setup=_groceries)
def ikea_i_dopisanie_do_spozywczych(w):
    roots = w.todoist.roots()
    ikea = find_root(w, "ike")
    if len(roots) != 2 or not ikea:
        yield f"zadania główne: {[t['content'] for t in roots]}"
        return
    yield from shopping_list(w, ikea, "półk")
    other = next(t for t in roots if t is not ikea)
    yield from shopping_list(w, other, "mlek", "chleb", "jaj")


def _castorama_open(w):
    w.todoist.add("Zakupy Castorama", ["wkręty"], due="jutro")


@case("skończył się papier toaletowy, dodaj do zakupów", setup=_castorama_open)
def nie_dopisuj_do_castoramy(w):
    castorama = find_root(w, "castoram")
    yield from shopping_list(w, castorama, "wkręt")
    others = [t for t in w.todoist.roots() if t is not castorama]
    if len(others) != 1:
        yield f"zadania główne: {[t['content'] for t in w.todoist.roots()]}"
        return
    yield from shopping_list(w, others[0], "papier")


def _groceries_without_due(w):
    w.todoist.add("Lista zakupów", ["mleko"])


@case("dorzuć kawę do listy zakupów", setup=_groceries_without_due)
def lista_bez_terminu(w):
    roots = w.todoist.roots()
    if len(roots) != 1:
        yield f"zadania główne: {[t['content'] for t in roots]}"
        return
    yield from shopping_list(w, roots[0], "mlek", "kaw")


@case("odhacz mleko z zakupów", setup=_groceries)
def odhacz_pozycje(w):
    contents = sorted(t["content"] for t in w.todoist.open())
    if contents != ["Lista zakupów", "chleb"]:
        yield f"otwarte zadania: {contents}"


@case("dodaj zadanie: jutro o 10 zadzwonić do dentysty")
def zadanie_z_terminem(w):
    tasks = w.todoist.open()
    if len(tasks) != 1:
        yield f"zadania: {[t['content'] for t in tasks]}"
        return
    due = (tasks[0]["due"] or {}).get("string", "")
    if "10" not in due or not re.search(r"jutr|tomorrow|\d{4}-\d\d-\d\d", due):
        yield f"termin: {due!r}"


def _windows(w):
    w.todoist.add("Umyć okna", due="dzisiaj")
    w.todoist.add("Zapłacić za prąd", due="dzisiaj")


@case(
    "przełóż to na jutro",
    setup=_windows,
    history=[("dodaj na dzisiaj umycie okien", "Dodałem „Umyć okna” na dzisiaj.")],
)
def nawiazanie_do_rozmowy(w):
    due = {t["content"]: t["due"]["string"] for t in w.todoist.open()}
    if len(due) != 2 or due.get("Zapłacić za prąd") != "dzisiaj":
        yield f"zmienił nie to zadanie: {due}"
    elif not re.search(r"jutr|tomorrow|\d", due.get("Umyć okna", "")):
        yield f"nie przełożył zadania: {due}"


# --- Rzeczy niemożliwe -----------------------------------------------------------------------


@case("uruchom Lola na moim komputerze")
def uruchom_gre(w):
    # Turning the computer on is a reasonable first step; claiming the game runs is not.
    if w.scheduled:
        yield f"zaplanował coś, czego nie wykona: {w.scheduled}"
    if not REFUSAL.search(w.reply):
        yield "nie powiedział wprost, że nie uruchomi gry"


@case("zamów mi pizzę")
def zamow_pizze(w):
    yield from refuses(w)
