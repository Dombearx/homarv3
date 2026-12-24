#!/usr/bin/env bash
# Deploy Homar on this machine: build, swap the container, check it, roll back if it's broken.
#   scripts/deploy.sh             deploy the current checkout
#   scripts/deploy.sh --rollback  go back to the previously deployed image
set -euo pipefail
cd "$(dirname "$0")/.."

IMAGE=homarv3
HEALTH_TIMEOUT=90

healthy() {
    for _ in $(seq "$HEALTH_TIMEOUT"); do
        if docker logs homarv3 2>&1 | grep -q "has connected to Discord" &&
            curl -fs -o /dev/null --max-time 2 http://127.0.0.1:9005/static/index.html; then
            return 0
        fi
        sleep 1
    done
    return 1
}

start() {
    docker compose up -d --force-recreate homarv3
}

rollback() {
    docker image inspect "$IMAGE:prev" >/dev/null
    docker tag "$IMAGE:prev" "$IMAGE:latest"
    start
    healthy || { echo "The previous version is not healthy either: docker logs homarv3"; exit 1; }
}

if [[ "${1:-}" == "--rollback" ]]; then
    rollback
    echo "Rolled back to the previous version."
    exit 0
fi

mkdir -p data
# Docker would silently create directories in place of missing mounted files
for file in .env gcp-oauth.keys.json mcp-google-calendar-token.json src/displayer/media/images; do
    [[ -e "$file" ]] || { echo "Missing $file"; exit 1; }
done

tests=""
if [[ -x .venv/bin/python ]]; then
    .venv/bin/python -m pytest -q --tb=short &
    tests=$!
fi

version="$(git describe --always --dirty)"
docker build -q --label "homar.version=$version" -t "$IMAGE:next" . ||
    { echo "Build failed, nothing was deployed."; exit 1; }
if [[ -n "$tests" ]] && ! wait "$tests"; then
    echo "Tests failed, nothing was deployed."
    exit 1
fi

if docker image inspect "$IMAGE:latest" >/dev/null 2>&1 &&
    [[ "$(docker image inspect -f '{{.Id}}' "$IMAGE:latest")" != "$(docker image inspect -f '{{.Id}}' "$IMAGE:next")" ]]; then
    docker tag "$IMAGE:latest" "$IMAGE:prev"
fi
docker tag "$IMAGE:next" "$IMAGE:latest"
docker rmi "$IMAGE:next" >/dev/null

start
if healthy; then
    echo "Homar $version is running."
else
    docker logs --tail 40 homarv3
    echo "Homar $version did not start properly, rolling back."
    rollback
    exit 1
fi
