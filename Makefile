.PHONY: run format test deploy rollback google_auth eval_install eval

run:
	poetry run python main.py

format:
	poetry run ruff format .

test:
	poetry run pytest

# Real-LLM evals on your own Claude Code login, against a fake home and Todoist.
# Example: make eval ARGS="--model sonnet --trials 3 --case lista"
eval_install:
	uv pip install --python .venv/bin/python -r evals/requirements.txt

eval:
	.venv/bin/python -m evals.run $(ARGS)

# Deploys on this machine and rolls back by itself if Homar doesn't come up
deploy:
	./scripts/deploy.sh

rollback:
	./scripts/deploy.sh --rollback

# Re-authorize Google Calendar (opens a browser); the token is mounted, so restart with `docker compose restart`
google_auth:
	GOOGLE_OAUTH_CREDENTIALS=./gcp-oauth.keys.json GOOGLE_CALENDAR_MCP_TOKEN_PATH=./mcp-google-calendar-token.json npx -y @cocal/google-calendar-mcp auth
