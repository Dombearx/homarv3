.PHONY: run format test docker_build docker_save manage_remote deploy google_auth eval_install eval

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

docker_build:
	docker system prune -f
	docker build -t homarv3 .

docker_save:
	mkdir -p ./images
	rm -rf ./images/homarv3.tar
	docker save -o ./images/homarv3.tar homarv3

manage_remote:
	ssh 192.168.50.30 "mkdir -p /home/domin/images /home/domin/homarv3"
	ssh 192.168.50.30 "rm -rf ./images/homarv3.tar"
	scp ./images/homarv3.tar domin@192.168.50.30:/home/domin/images
	scp ./docker-compose.yml domin@192.168.50.30:/home/domin/homarv3/
	scp ./.env domin@192.168.50.30:/home/domin/homarv3/
	scp ./gcp-oauth.keys.json ./mcp-google-calendar-token.json domin@192.168.50.30:/home/domin/homarv3/
	ssh 192.168.50.30 "cd /home/domin/homarv3; docker compose stop"
	ssh 192.168.50.30 "cd /home/domin/homarv3; docker compose down"
	ssh 192.168.50.30 "docker load -i /home/domin/images/homarv3.tar"
	ssh 192.168.50.30 "docker image prune -f"
	ssh 192.168.50.30 "docker system prune -f"
	ssh 192.168.50.30 "cd /home/domin/homarv3; docker compose up -d"

deploy: docker_build docker_save manage_remote

# Re-authorize Google Calendar (opens a browser); then run `make deploy` to ship the new token
google_auth:
	GOOGLE_OAUTH_CREDENTIALS=./gcp-oauth.keys.json GOOGLE_CALENDAR_MCP_TOKEN_PATH=./mcp-google-calendar-token.json npx -y @cocal/google-calendar-mcp auth
