"""The model Homar runs on."""

import os

from pydantic_ai.models.openai import OpenAIResponsesModel, OpenAIResponsesModelSettings
from pydantic_ai.providers.openai import OpenAIProvider

HOMAR_MODEL = os.getenv("HOMAR_MODEL", "openai:gpt-5.4-mini")

settings = OpenAIResponsesModelSettings(
    openai_reasoning_effort="low",
    openai_reasoning_summary="concise",
)


def build_model(model_name: str) -> OpenAIResponsesModel | str:
    """Build the OpenAI model with tools revealed as plain tool-list additions.

    With OpenAI's native `additional_tools` reveal, gpt-5.4-mini often doesn't notice the
    tools of a capability it has just loaded and starts calling unrelated tools. Listing the
    revealed tools in `tools` costs a prompt-cache miss but works reliably.
    """
    provider_name, _, name = model_name.partition(":")
    if provider_name not in ("openai", "openai-responses"):
        return model_name
    profile = OpenAIProvider().model_profile(name) or {}
    profile = {**profile, "tool_addition_mode": None, "tool_deferral_mode": None}
    return OpenAIResponsesModel(name, profile=profile)
