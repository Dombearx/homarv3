import asyncio
import os
import re
import threading
import warnings

# Suppress audioop deprecation warning from discord.py as we don't use voice features
# discord.py 2.6.4+ handles Python 3.13+ via audioop-lts dependency
warnings.filterwarnings("ignore", category=DeprecationWarning, module="discord.player")

import aiohttp
import discord
from discord.ext import commands
import httpx
from loguru import logger
from dotenv import load_dotenv
import logfire
import uvicorn
from pydantic_ai import (
    DeferredToolRequests,
    UnexpectedModelBehavior,
    ImageUrl,
    ModelMessage,
)
from src.models.schemas import MyDeps, UserType
from src.conversation import ThreadMessage, build_history, dump_run
from src.scheduler import DeliveryError, Scheduler
from src.store import Job, Store
from src.agents_as_tools.image_generation_agent import (
    image_generation_agent,
    generate_image,
)
from src.homar import run_homar_with_history
from src.discord_approval import request_approval
from src.models.schemas import get_user_type_from_discord_roles
import platform

logfire.configure(send_to_logfire=True)
logfire.instrument_pydantic_ai()


def in_wsl():
    version = platform.release().lower()
    if "microsoft" in version or "wsl" in version:
        return True

    try:
        with open("/proc/version", "rt") as f:
            return "microsoft" in f.read().lower()
    except FileNotFoundError:
        return False


load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")

if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN is not set in the environment")

intents = discord.Intents.default()
intents.message_content = True
intents.messages = True

bot = commands.Bot(command_prefix="!", intents=intents)


def _split_message(text: str, limit: int = 2000) -> list[str]:
    """Split text into Discord-sized chunks, preferring line breaks."""
    chunks = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut <= 0:
            cut = limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        chunks.append(text)
    return chunks


def _sanitize_thread_name(s: str, max_len: int = 30) -> str:
    s = re.sub(r"\s+", " ", (s or "").strip())
    s = re.sub(r"[^\w\- ,.()]+", "", s)
    return s[:max_len] or "discussion"


NOTIFICATION_CHANNEL_NAME = "powiadomienia"


async def _send_notification_to_channel(message: str) -> bool:
    """Send a push notification to the 'powiadomienia' channel.

    Returns True on success, False if the channel was not found.
    """
    for guild in bot.guilds:
        channel = discord.utils.get(guild.text_channels, name=NOTIFICATION_CHANNEL_NAME)
        if channel is not None:
            await channel.send(message)
            logger.info(
                f"Sent push notification to #{NOTIFICATION_CHANNEL_NAME} in guild '{guild.name}'"
            )
            return True
    logger.error(f"Could not find channel #{NOTIFICATION_CHANNEL_NAME} in any guild")
    return False


def _extract_image_attachments(message: discord.Message) -> list[ImageUrl]:
    """Extract image attachments from a Discord message."""
    images = []
    for attachment in message.attachments:
        if attachment.content_type and attachment.content_type.startswith("image/"):
            images.append(ImageUrl(url=attachment.url))
    return images


def _message_content(message: discord.Message) -> list:
    """Text and images of a Discord message."""
    text = [message.content] if message.content else []
    return text + _extract_image_attachments(message)


async def _get_thread_history(
    thread: discord.Thread, exclude_message_id: int, with_tools: bool
) -> list[ModelMessage]:
    """The last 100 messages of the thread, with the tools Homar used."""
    messages = [
        ThreadMessage(msg.id, msg.author.bot, _message_content(msg))
        async for msg in thread.history(limit=100)
        # The message being answered is sent separately as the new prompt
        if msg.type == discord.MessageType.default and msg.id != exclude_message_id
    ]
    messages.reverse()
    logger.info(
        f"Fetched {len(messages)} messages from thread {thread.id} ({thread.name})"
    )
    return build_history(messages, store, with_tools)


async def _respond(
    thread: discord.abc.Messageable,
    content: list,
    history: list[ModelMessage],
    deps: MyDeps,
    trigger_message_id: int,
) -> None:
    """Run Homar and send the answer (or the error) to the thread."""
    try:
        async with thread.typing():
            response, new_messages, images = await run_homar_with_history(
                new_message=content, history=history, deps=deps
            )
            if isinstance(response, DeferredToolRequests):
                # Only happens when no approval callback handled the request
                response = (
                    "Ta akcja wymaga zatwierdzenia, ale nie udało się o nie zapytać."
                )

            replies = [await thread.send(chunk) for chunk in _split_message(response)]
            store.save_run(
                trigger_message_id, dump_run(new_messages), [r.id for r in replies]
            )

            for image_path in images:
                try:
                    if os.path.exists(image_path):
                        await thread.send(file=discord.File(image_path))
                        logger.info(f"Sent image: {image_path}")
                    else:
                        logger.warning(f"Image file not found: {image_path}")
                except Exception as img_error:
                    logger.error(f"Failed to send image {image_path}: {img_error}")
    except UnexpectedModelBehavior as e:
        logger.error(f"Tool retry limit exceeded: {e} (cause: {e.__cause__})")
        await _send_error(
            thread,
            "Nie udało mi się wykonać tej operacji pomimo kilku prób. Proszę spróbować "
            "ponownie z innym sformułowaniem lub podać więcej szczegółów.",
        )
    except Exception as e:
        logger.exception(f"Error processing message: {e}")
        await _send_error(thread, f"Error getting response: {e}")


async def _send_error(thread: discord.abc.Messageable, text: str) -> None:
    try:
        await thread.send(text[:2000])
    except Exception as e:
        logger.error(f"Failed to send error message: {e}")


async def _run_job(job: Job, missed: bool) -> None:
    """Announce a scheduled command in its thread and execute it for the person who set it."""
    mention = f"<@{job.user_id}> " if job.user_id else ""
    note = "Nie działałem o tej porze, więc nie wykonałem: " if missed else ""
    try:
        thread = bot.get_channel(job.thread_id) or await bot.fetch_channel(
            job.thread_id
        )
        announcement = await thread.send(
            f"⏰ {mention}{note}{job.command}"[:2000],
            # The command is free text: it must not ping @everyone
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False),
        )
    except discord.NotFound:
        logger.warning(f"Thread of job {job.id} no longer exists")
        return
    except (discord.DiscordException, aiohttp.ClientError, OSError) as e:
        raise DeliveryError(repr(e)) from e
    if missed:
        return

    deps = MyDeps(
        thread_id=job.thread_id,
        send_notification_callback=_send_notification_to_channel,
        store=store,
        is_scheduled_run=True,
        user_id=job.user_id,
        username=job.username,
        user_type=UserType(job.user_type),
        approval_callback=lambda requests: request_approval(thread, requests),
    )
    # Commands are self-contained, so a daily one doesn't drag its whole thread along
    await _respond(
        thread, [f"[Zaplanowane polecenie] {job.command}"], [], deps, announcement.id
    )


store = Store()
scheduler = Scheduler(store, _run_job)


@bot.event
async def on_ready():
    print(f"{bot.user} has connected to Discord!")
    scheduler.start()


@bot.event
async def on_message(message: discord.Message):
    if message.author == bot.user:
        return

    # if the machine is not wsl and channel is testy - skip
    if message.channel.name == "testy":
        if not in_wsl():
            return

    if message.channel.name == "rpg" or message.channel.name == "rpg2":
        start_time = asyncio.get_event_loop().time()
        mode = "horror" if message.channel.name == "rpg2" else "standard"
        image_description = await image_generation_agent.run(
            message.content, deps=MyDeps(mode=mode)
        )
        image_filename = await asyncio.to_thread(
            generate_image, image_description.output, "rpg_scene"
        )
        logger.info(f"Generated {mode} RPG image: {image_filename}")
        try:
            async with httpx.AsyncClient() as client:
                await client.get(f"http://127.0.0.1:9005/show_image/{image_filename}")
        except Exception as e:
            logger.error(f"Failed to display image: {e}")
        end_time = asyncio.get_event_loop().time()
        logger.info(
            f"RPG image generation and display took {end_time - start_time:.2f} seconds."
        )
        return

    if isinstance(message.channel, discord.Thread):
        thread = message.channel
    else:
        try:
            thread_name = _sanitize_thread_name(
                message.content or f"from {message.author.display_name}"
            )
            thread = await message.create_thread(name=thread_name)
        except Exception:
            thread = message.channel

    role_names = [r.name for r in getattr(message.author, "roles", [])]
    user_type = get_user_type_from_discord_roles(role_names)
    try:
        history = await _get_thread_history(
            thread, message.id, with_tools=user_type != UserType.GUEST
        )
    except Exception as e:
        logger.exception(f"Could not read thread history: {e}")
        await _send_error(thread, f"Error getting response: {e}")
        return

    deps = MyDeps(
        thread_id=thread.id,
        send_notification_callback=_send_notification_to_channel,
        store=store,
        user_id=str(message.author.id),
        username=message.author.display_name,
        user_type=user_type,
        approval_callback=lambda requests: request_approval(thread, requests),
    )
    await _respond(thread, _message_content(message), history, deps, message.id)


def run_discord_bot():
    bot.run(TOKEN)


def run_fastapi():
    uvicorn.run(
        "src.displayer.main:app",
        host="0.0.0.0",
        port=9005,
        log_level="info",
    )


if __name__ == "__main__":
    threading.Thread(target=run_fastapi, daemon=True).start()
    run_discord_bot()
    print("Discord bot has stopped running.")
