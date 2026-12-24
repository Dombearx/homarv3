"""Thread history with the tools Homar used, so follow-ups don't start from scratch.

Discord is the source of what was said; the store adds what was done. Messages without a stored
run (older ones, other bots, failed runs) are used as plain text.
"""

from dataclasses import dataclass
from typing import Any

from pydantic_ai import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from src.store import Store

# Capabilities load anew in every run, and an old device state would only mislead
FORGOTTEN_TOOLS = {"load_capability", "GetLiveContext"}
MAX_RESULT_CHARS = 1500
RUNS_WITH_TOOLS = 15


@dataclass
class ThreadMessage:
    id: int
    from_bot: bool
    content: list[Any]  # text and ImageUrl


def dump_run(new_messages: list[ModelMessage]) -> str:
    """Keep the texts and completed tool calls of a run, without the prompt.

    Parts are rebuilt from scratch: provider-specific ids and reasoning can't be replayed later.
    """
    returned = {
        part.tool_call_id
        for message in new_messages
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_name not in FORGOTTEN_TOOLS
    }
    kept: list[ModelMessage] = []
    for message in new_messages:
        parts: list[Any] = []
        for part in message.parts:
            if isinstance(part, TextPart) and part.content:
                parts.append(TextPart(part.content))
            elif isinstance(part, ToolCallPart) and part.tool_call_id in returned:
                parts.append(ToolCallPart(part.tool_name, part.args, part.tool_call_id))
            elif isinstance(part, ToolReturnPart) and part.tool_call_id in returned:
                content = part.model_response_str()
                if len(content) > MAX_RESULT_CHARS:
                    content = content[:MAX_RESULT_CHARS] + "... (skrócono)"
                parts.append(ToolReturnPart(part.tool_name, content, part.tool_call_id))
        if parts:
            message_type = (
                ModelRequest if isinstance(message, ModelRequest) else ModelResponse
            )
            kept.append(message_type(parts=parts))
    return ModelMessagesTypeAdapter.dump_json(kept).decode()


def build_history(
    messages: list[ThreadMessage], store: Store, with_tools: bool = True
) -> list[ModelMessage]:
    """Convert thread messages (oldest first) to model history.

    Pass `with_tools=False` for guests: tool results may hold more than was said in the thread,
    such as the calendar of the household.
    """
    runs = store.runs([m.id for m in messages]) if with_tools else {}
    recent = {m.id for m in [m for m in messages if m.id in runs][-RUNS_WITH_TOOLS:]}
    replies = {reply for id_ in recent for reply in runs[id_].reply_ids}

    history: list[ModelMessage] = []
    for message in messages:
        if message.id in recent:
            history.append(ModelRequest(parts=[UserPromptPart(message.content)]))
            history += ModelMessagesTypeAdapter.validate_json(runs[message.id].messages)
        elif message.id in replies or not message.content:
            continue
        elif message.from_bot:
            text = "\n".join(c for c in message.content if isinstance(c, str))
            if text:
                history.append(ModelResponse(parts=[TextPart(text)]))
        else:
            history.append(ModelRequest(parts=[UserPromptPart(message.content)]))
    return history
