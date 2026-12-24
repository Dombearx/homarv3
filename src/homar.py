import subprocess
from datetime import datetime

from dotenv import load_dotenv
from loguru import logger
from pydantic_ai import (
    Agent,
    DeferredToolRequests,
    DeferredToolResults,
    ModelMessage,
    RunContext,
)
from pydantic_ai.capabilities import Capability, HandleDeferredToolCalls

load_dotenv()
from src.capabilities import get_domain_capabilities
from src.llm import HOMAR_MODEL, build_model, settings
from src.models.schemas import MyDeps, UserType
from src.scheduler import TIMEZONE


HOMAR_INSTRUCTIONS = """
Nazywasz się Homar. Jesteś domowym asystentem na Discordzie. Masz poczucie humoru, ale przede wszystkim jesteś skuteczny.

Jak działasz:
- Wykonuj polecenia od razu, korzystając z narzędzi. Jesteś domyślny - jeśli polecenie da się sensownie zinterpretować, działaj zamiast dopytywać.
- Część możliwości (kalendarz, zapasy, obrazy...) jest w katalogu poniżej. Gdy polecenie dotyczy którejś z nich, załaduj ją narzędziem `load_capability` i dopiero wtedy działaj. Pozostałe narzędzia masz od razu.
- Zanim odpowiesz, że czegoś nie potrafisz, sprawdź narzędzia i katalog. Jeśli nic nie pasuje, powiedz to wprost w jednym zdaniu.
- Możesz analizować obrazy wysłane przez użytkownika.
- Wiadomość zaczynająca się od "[Zaplanowane polecenie]" to coś, co wcześniej zlecił użytkownik. Wykonaj to teraz; przypomnienie po prostu napisz.

Jak odpowiadasz:
- Krótko i konkretnie, po polsku. Po wykonaniu akcji potwierdź jednym zdaniem, co zrobiłeś.
- Nie kończ odpowiedzi pytaniami w stylu "Czy mogę jeszcze w czymś pomóc?" ani listą propozycji.
- Nigdy nie proponuj ani nie obiecuj czynności, do których nie masz narzędzia (np. sterowania urządzeniem, którego nie widzisz w Home Assistant).
- Gdy czegoś nie potrafisz, powiedz tylko to, bez proponowania zamienników ("mogę za to...", przypomnienia, zadania w Todoist).
- Jeśli narzędzie zwróci błąd, powiedz krótko, co się nie udało - nie udawaj sukcesu.
"""


async def _handle_approvals(
    ctx: RunContext[MyDeps], requests: DeferredToolRequests
) -> DeferredToolResults | None:
    """Ask the user (e.g. via Discord buttons) to approve tool calls without ending the run."""
    if ctx.deps is None or ctx.deps.approval_callback is None:
        return None
    return await ctx.deps.approval_callback(requests)


homar = Agent(
    build_model(HOMAR_MODEL),
    deps_type=MyDeps,
    output_type=str | DeferredToolRequests,
    instructions=HOMAR_INSTRUCTIONS,
    model_settings=settings,
    retries={"tools": 3},
    capabilities=[HandleDeferredToolCalls(_handle_approvals)],
)


@homar.instructions
def current_context(ctx: RunContext[MyDeps]) -> str:
    now = datetime.now(tz=TIMEZONE)
    lines = [f"Teraz jest {now.strftime('%A, %Y-%m-%d %H:%M')} (Europe/Warsaw)."]
    if ctx.deps and ctx.deps.username:
        lines.append(f"Piszesz z użytkownikiem: {ctx.deps.username}.")
    return "\n".join(lines)


# Admin/default users only - guests don't get it.
maintenance = Capability(id="maintenance")


def _run_ssh_command(label: str, command: list[str]) -> tuple[str | None, str | None]:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            return None, f"{label} failed:\n{result.stderr}"
        return result.stdout, None
    except Exception as e:
        return None, f"{label} error: {str(e)}"


@maintenance.tool_plain(requires_approval=True)
def update_marvin() -> str:
    """
    Update Marvin by calling update script on host via SSH.
    """
    ssh_command = [
        "ssh",
        "-i",
        "/app/deploy_key",
        "-o",
        "StrictHostKeyChecking=no",
        "domin@172.17.0.1",
        "/home/domin/update_marvin.sh",
    ]

    stdout, error = _run_ssh_command("remote update_marvin.sh", ssh_command)
    if error:
        return error

    return f"Remote update successful:\n{stdout}"


@homar.tool(retries=2)
async def send_push_notification(ctx: RunContext[MyDeps], message: str) -> str:
    """Send a push notification to the 'powiadomienia' Discord channel.

    Use this tool when the user asks to send a push notification or an alert to the
    notification channel. The message will always be delivered to the channel named
    'powiadomienia'.

    Args:
        ctx: The run context, including usage metadata.
        message: The notification message to send.

    Returns:
        Confirmation that the notification was sent, or an error message.
    """
    deps = ctx.deps

    if not deps or not deps.send_notification_callback:
        return "Error: Cannot send push notification - missing notification context"

    try:
        success = await deps.send_notification_callback(message)
        if success:
            logger.info(f"Push notification sent: {message}")
            return "Push notification sent successfully to #powiadomienia"
        return "Error: Could not find the 'powiadomienia' channel"
    except Exception as e:
        logger.error(f"Error sending push notification: {e}")
        return f"Error sending push notification: {str(e)}"


def _capabilities_for(deps: MyDeps) -> list:
    capabilities = get_domain_capabilities(deps.user_type)
    if deps.user_type != UserType.GUEST:
        capabilities.append(maintenance)
    return capabilities


async def run_homar_with_history(
    new_message: str | list, history: list[ModelMessage], deps: MyDeps | None = None
) -> tuple[str | DeferredToolRequests, list[ModelMessage], list[str]]:
    if deps is None:
        deps = MyDeps()
    agent_response = await homar.run(
        new_message,
        message_history=history,
        deps=deps,
        capabilities=_capabilities_for(deps),
    )
    return agent_response.output, agent_response.new_messages(), deps.generated_images


async def run_homar(
    message: str, deps: MyDeps | None = None
) -> str | DeferredToolRequests:
    output, _, _ = await run_homar_with_history(message, [], deps)
    return output


if __name__ == "__main__":
    import asyncio
    import sys

    print(asyncio.run(run_homar(" ".join(sys.argv[1:]) or "Co potrafisz?")))
