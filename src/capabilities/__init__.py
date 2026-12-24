"""Homar's capabilities, filtered by the user's permissions.

The ones used all the time are always loaded; the rest (`defer_loading`) on demand, so that the
model doesn't have to choose among dozens of tools.
"""

from pydantic_ai.capabilities import AbstractCapability

from src.capabilities.google_calendar import google_calendar
from src.capabilities.grocy import grocy
from src.capabilities.home_assistant import home_assistant
from src.capabilities.humblebundle import humblebundle
from src.capabilities.image_generation import image_generation
from src.capabilities.memory import memory
from src.capabilities.scheduling import scheduling
from src.capabilities.todoist import todoist
from src.capabilities.web_search import web_search
from src.models.schemas import GUEST_ALLOWED_CAPABILITIES, UserType

DOMAIN_CAPABILITIES: list[AbstractCapability] = [
    home_assistant,
    todoist,
    scheduling,
    memory,
    web_search,
    google_calendar,
    grocy,
    image_generation,
    humblebundle,
]


def get_domain_capabilities(user_type: UserType) -> list[AbstractCapability]:
    if user_type == UserType.GUEST:
        return [c for c in DOMAIN_CAPABILITIES if c.id in GUEST_ALLOWED_CAPABILITIES]
    return list(DOMAIN_CAPABILITIES)
