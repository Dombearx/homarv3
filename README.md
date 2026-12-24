# Homarv3 Discord Bot

A Polish-speaking home assistant Discord bot powered by PydanticAI, with integrations for Home Assistant, Todoist, Grocy, Google Calendar, and image generation.

## Features

- **Home Assistant Integration**: Control smart home devices (lights, PC, etc.)
- **Todoist Integration**: Manage tasks, shopping lists, and reminders
- **Grocy Integration**: Home groceries management
- **Google Calendar Integration**: Manage calendar events, appointments, and meetings
- **HumbleBundle Integration**: Check available game, book, and software bundles from HumbleBundle.com
- **Image Generation**: Generate RPG scene images
- **Scheduled Commands**: One-off ("za godzinę") and recurring ("codziennie o 22") commands that survive restarts
- **Memory**: Lasting facts about the household and each person, added and removed by asking
- **Web Search**: Done by a separate agent without access to the home, so web pages can't control it
- **Conversation History**: Discord threads, together with the tools Homar used in them
- **On-Demand Capabilities**: One agent always has Home Assistant, Todoist, scheduling, memory and web search; Calendar, Grocy, images and HumbleBundle are in a short catalog and loaded only when needed (pydantic-ai v2 `defer_loading`)

## Project Structure

```
homarv3/
├── src/
│   ├── capabilities/            # Instructions + tools per domain
│   │   ├── home_assistant.py    # Home Assistant MCP + live device state
│   │   ├── todoist.py           # Todoist API v1 tools (shopping lists as task + subtasks)
│   │   ├── scheduling.py        # Scheduled and recurring commands
│   │   ├── memory.py            # Remembered facts
│   │   ├── web_search.py        # Web search by a separate agent
│   │   ├── google_calendar.py   # Google Calendar MCP (npx @cocal/google-calendar-mcp)
│   │   ├── grocy.py             # Grocy stock management
│   │   ├── image_generation.py  # Image generation via RunPod
│   │   └── humblebundle.py      # HumbleBundle deals
│   ├── agents_as_tools/         # Image prompt-writing agent, RPG prompts, ComfyUI workflow
│   ├── integrations/            # HumbleBundle scraping helpers
│   ├── scheduler.py             # Runs scheduled commands when due
│   ├── store.py                 # SQLite: scheduled commands, memories, past runs
│   ├── conversation.py          # Thread history with tool calls
│   ├── llm.py                   # Model setup
│   ├── displayer/               # FastAPI image viewer service
│   ├── grocy_mcp/              # Grocy API functions
│   ├── homar.py                # Main Homar agent
│   └── models/
│       └── schemas.py          # Pydantic models
├── docs/
├── main.py                     # Discord bot entry point
├── pyproject.toml              # Poetry configuration
└── Dockerfile                  # Docker configuration
```

## Installation

1. **Clone the repository**:
   ```bash
   git clone <repository-url>
   cd homarv3
   ```

2. **Install Poetry** (if not already installed):
   ```bash
   curl -sSL https://install.python-poetry.org | python3 -
   ```

3. **Install dependencies**:
   ```bash
   poetry install
   ```

4. **Set up environment variables**:
   Create a `.env` file with the following variables:
   ```
   DISCORD_TOKEN=your_discord_bot_token
   TODOIST_TOKEN=your_todoist_token
   OPENAI_API_KEY=your_openai_api_key
   GOOGLE_CALENDAR_CREDENTIALS_PATH=/path/to/credentials.json
   # Add other required tokens
   ```

5. **Set up Google Calendar credentials** (if using Google Calendar integration):
   
   a. Go to [Google Cloud Console](https://console.cloud.google.com/)
   
   b. Create a new project or select an existing one
   
   c. Enable the Google Calendar API:
      - Navigate to "APIs & Services" > "Library"
      - Search for "Google Calendar API"
      - Click "Enable"
   
   d. Configure OAuth consent screen:
      - Go to "APIs & Services" > "OAuth consent screen"
      - Choose "External" and click "Create"
      - Fill in the required fields (App name, User support email, Developer contact)
      - Add the scopes:
        - `https://www.googleapis.com/auth/calendar.readonly`
        - `https://www.googleapis.com/auth/calendar.events`
      - Add test users if needed
   
   e. Create OAuth credentials:
      - Go to "APIs & Services" > "Credentials"
      - Click "Create Credentials" > "OAuth client ID"
      - Choose "Desktop app" as the application type
      - Download the credentials JSON file
      - Save it as `gcp-oauth.keys.json` and set the path in `GOOGLE_CALENDAR_CREDENTIALS_PATH` environment variable
   
   f. On first run, the MCP server will open a browser for OAuth authorization. Follow the prompts to authorize access.

6. **Install Node.js** (required for Google Calendar MCP server):
   The Google Calendar agent uses the `@cocal/google-calendar-mcp` npm package which runs via `npx`.
   ```bash
   # Install Node.js if not already installed
   # On Ubuntu/Debian:
   sudo apt-get install nodejs npm
   
   # On macOS:
   brew install node
   ```

## Running the Application

### Using Poetry

```bash
poetry run python main.py
```

This will start both:
- The Discord bot (connects to Discord)
- The FastAPI image displayer service (port 9005)

### Using Docker

```bash
make deploy     # tests, build, swap the container, check it; rolls back if it doesn't start
make rollback   # return to the previously deployed version
```

Run it on the server, in this repository. `.env`, the two Google credential files and `src/displayer/media/` (music and images for the displayer) must exist locally; they are mounted and not in git. Scheduled commands, memories and past runs are in `data/homar.db`, also mounted and not in git. A command that is more than 15 minutes late (Homar was down) is reported instead of executed.

## Usage

The bot responds to messages in Discord channels and threads. It supports:

1. **Natural language commands**: Just talk to it naturally in Polish or English
2. **Home control**: "Włącz światło w sypialni" (Turn on bedroom light)
3. **Task management**: "Dodaj mleko do listy zakupów" (Add milk to shopping list)
4. **Calendar management**: "Co mam w kalendarzu jutro?" (What's on my calendar tomorrow?)
5. **HumbleBundle deals**: "Pokaż aktualne bundle na HumbleBundle" (Show current HumbleBundle deals)
6. **Scheduled actions**: "Wyłącz światło za godzinę", "Codziennie o 22 gaś światła", "Co masz zaplanowane?"
7. **Memory**: "Zapamiętaj, że wkręty kupujemy w Castoramie", "Co o mnie pamiętasz?"
8. **Web search**: "Do której jest dziś otwarta Castorama?"
9. **RPG image generation**: In #rpg or #rpg2 channels

## Development

### Code Formatting

```bash
make format
```

This runs `ruff format` on the codebase.

### Adding New Tools

To add a new tool for the Homar agent:

1. Define the tool in `src/homar.py` using the `@homar.tool` decorator
2. Implement the tool function with appropriate parameters and return type
3. Update the agent instructions if needed
4. Test the tool by interacting with the bot

Example:
```python
@homar.tool
async def my_new_tool(ctx: RunContext[MyDeps], parameter: str) -> str:
    """Tool description for the AI to understand when to use it."""
    # Implementation
    return "result"
```

## Architecture Notes

- **PydanticAI**: AI agent framework with tool support
- **Discord.py**: Discord bot integration
- **MCP (Model Context Protocol)**: Used for external API integrations
- **FastMCP**: Toolset for Grocy integration
- **Logfire**: Observability and logging
- **asyncio**: Asynchronous task scheduling for delayed messages

## License

MIT License - see LICENSE file for details.

## Evals (real LLM, fake home)

`evals/` runs Homar's real prompt and Todoist tools with a real model against an in-memory Home Assistant and Todoist, and checks the final state. Production services are never contacted. The model runs through the Claude Agent SDK on your own Claude Code login.

```bash
make eval_install                                        # once
make eval ARGS="--model haiku --trials 3"                # haiku, sonnet, opus
make eval ARGS="--case lista"                            # only matching cases
```

Differences from production: all capabilities are loaded upfront, and only Home Assistant and Todoist are available. Add new cases in `evals/cases.py`.
