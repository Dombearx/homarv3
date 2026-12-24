"""Run Homar's Pydantic AI agent on a Claude subscription, through the Claude Agent SDK.

Claude Code owns its own agent loop, while Homar's loop lives in Pydantic AI. The bridge exposes
Homar's tools to Claude as MCP tools whose handlers do not run anything: they hand the call over
to Pydantic AI (which validates, approves and executes it) and wait for the result.

For local evals only: it uses the login of the person running it.
"""

import asyncio
import os
import tempfile
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    RateLimitEvent,
    ResultMessage,
    SdkMcpTool,
    create_sdk_mcp_server,
)
from pydantic_ai import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RequestUsage

SERVER = "homar"
# Any of these would silently bill an API account instead of the subscription.
BILLED_CREDENTIALS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


class RateLimited(RuntimeError):
    """The subscription limit is exhausted; further trials would only fail."""


class ClaudeCodeSession:
    """One agent run. Create a new instance for every run."""

    def __init__(self, model: str, effort: str = "low", timeout: float = 120):
        if found := [name for name in BILLED_CREDENTIALS if os.getenv(name)]:
            raise RuntimeError(
                f"Unset {', '.join(found)}: evals run on the subscription."
            )
        self.model_name = model
        self.effort = effort
        self.timeout = timeout
        self.result: ResultMessage | None = None
        self._events: asyncio.Queue[ToolCallPart | ResultMessage | Exception] = (
            asyncio.Queue()
        )
        self._pending: dict[str, asyncio.Future[tuple[str, bool]]] = {}
        self._driver: asyncio.Task | None = None
        self._tool_names: set[str] = set()

    def model(self) -> FunctionModel:
        return FunctionModel(self._request, model_name=f"claude-code:{self.model_name}")

    async def close(self) -> None:
        if self._driver and not self._driver.done():
            self._driver.cancel()
        if self._driver:
            await asyncio.gather(self._driver, return_exceptions=True)

    async def _request(
        self, messages: list[ModelMessage], info: AgentInfo
    ) -> ModelResponse:
        names = {tool.name for tool in info.function_tools}
        if self._driver is None:
            self._tool_names = names
            self._driver = asyncio.create_task(
                self._drive(render_prompt(messages), info)
            )
        else:
            if names != self._tool_names:
                raise RuntimeError("The tool list must not change during a run.")
            self._deliver_results(messages[-1])

        async with asyncio.timeout(self.timeout):
            event = await self._events.get()
        if isinstance(event, Exception):
            raise event
        if isinstance(event, ToolCallPart):
            return ModelResponse(parts=[event], usage=RequestUsage())
        return ModelResponse(parts=[TextPart(event.result or "")], usage=RequestUsage())

    def _deliver_results(self, message: ModelMessage) -> None:
        for part in message.parts:
            future = self._pending.pop(getattr(part, "tool_call_id", ""), None)
            if future is None:
                continue
            if hasattr(part, "model_response_str"):
                future.set_result((part.model_response_str(), False))
            else:
                future.set_result((part.model_response(), True))

    def _tool(self, name: str, description: str, schema: dict[str, Any]) -> SdkMcpTool:
        async def handler(args: dict[str, Any]) -> dict[str, Any]:
            call = ToolCallPart(tool_name=name, args=args)
            future = asyncio.get_running_loop().create_future()
            self._pending[call.tool_call_id] = future
            await self._events.put(call)
            text, is_error = await future
            return {"content": [{"type": "text", "text": text}], "is_error": is_error}

        return SdkMcpTool(
            name=name, description=description, input_schema=schema, handler=handler
        )

    async def _drive(self, prompt: str, info: AgentInfo) -> None:
        tools = [
            self._tool(t.name, t.description or "", t.parameters_json_schema)
            for t in info.function_tools
        ]
        try:
            with tempfile.TemporaryDirectory(prefix="homar-eval-") as cwd:
                options = ClaudeAgentOptions(
                    model=self.model_name,
                    effort=self.effort,
                    system_prompt=info.instructions or "",
                    tools=[],  # no Bash, files or web: only Homar's tools
                    mcp_servers={SERVER: create_sdk_mcp_server(SERVER, tools=tools)},
                    allowed_tools=[f"mcp__{SERVER}__{t.name}" for t in tools],
                    strict_mcp_config=True,
                    setting_sources=[],  # no CLAUDE.md, hooks or plugins of the user
                    permission_mode="dontAsk",
                    max_turns=15,
                    verbatim_prompts=True,
                    cwd=cwd,
                    # Tools stay in the prompt instead of behind Claude Code's tool search
                    env={"ENABLE_TOOL_SEARCH": "false"},
                    extra_args={"no-session-persistence": None},
                )
                async with ClaudeSDKClient(options) as client:
                    await client.query(prompt)
                    async for message in client.receive_response():
                        await self._handle(message)
        except Exception as e:
            await self._events.put(e)

    async def _handle(self, message: Any) -> None:
        if isinstance(message, RateLimitEvent):
            if message.rate_limit_info.status == "rejected":
                raise RateLimited("Claude subscription limit reached.")
        elif isinstance(message, AssistantMessage) and message.error == "rate_limit":
            raise RateLimited("Claude subscription limit reached.")
        elif isinstance(message, ResultMessage):
            self.result = message
            if message.is_error:
                raise RuntimeError(f"Claude Code: {message.subtype}: {message.result}")
            await self._events.put(message)


def render_prompt(messages: list[ModelMessage]) -> str:
    """The last user message, preceded by the text-only thread history Homar gets from Discord."""
    turns: list[str] = []
    for message in messages:
        if isinstance(message, ModelRequest):
            role, kind = "Użytkownik", "user-prompt"
        else:
            role, kind = "Homar", "text"
        for part in message.parts:
            if part.part_kind != kind:
                continue
            content = part.content
            if not isinstance(content, str):
                content = "\n".join(c for c in content if isinstance(c, str))
            turns.append(f"{role}: {content}")
    *history, current = turns
    current = current.removeprefix("Użytkownik: ")
    if not history:
        return current
    return (
        "<historia_wątku>\n"
        + "\n".join(history)
        + f"\n</historia_wątku>\n\nNowa wiadomość użytkownika:\n{current}"
    )
