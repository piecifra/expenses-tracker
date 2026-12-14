#!/usr/bin/env bash
# End-to-end smoke test for the compose examples.
#
#   SMOKE_DB=sqlite   bash scripts/ci/compose-smoke.sh
#   SMOKE_DB=postgres bash scripts/ci/compose-smoke.sh   # needs P0.2 merged
#
# Checks: image builds, container becomes healthy via /api/ready, login works,
# an expense can be added and edited through the API, the edit survives a
# restart, and the image runs as non-root. For PostgreSQL it also stops the DB
# and asserts that /api/ready fails.
#
# Works with Docker Compose (CI) and with podman-compose locally:
#   COMPOSE="podman-compose" CONTAINER_ENGINE=podman SMOKE_DB=sqlite bash ...
set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$ROOT"

SMOKE_DB=${SMOKE_DB:-sqlite}
COMPOSE=${COMPOSE:-"docker compose"}
CONTAINER_ENGINE=${CONTAINER_ENGINE:-docker}
PORT=${SMOKE_PORT:-18090}
PROJECT="expenses-smoke-$$"
APP_CONTAINER="expenses-smoke-app-$$"
DB_CONTAINER="expenses-smoke-db-$$"
IMAGE="expenses-smoke:$$"
WORKDIR=$(mktemp -d "${TMPDIR:-/tmp}/expenses-smoke.XXXXXX")
COOKIES="$WORKDIR/cookies.txt"
BASE="http://127.0.0.1:$PORT"

export APP_PASSWORD="smoke-password-$$"
export PORT PUID="$(id -u)" PGID="$(id -g)" TZ=UTC BACKGROUND_TASKS=0 FX_ENABLED=0
export IMAGE_NAME="$IMAGE" CONTAINER_NAME="$APP_CONTAINER" POSTGRES_CONTAINER_NAME="$DB_CONTAINER"
export DATA_VOLUME="$WORKDIR/data"
mkdir -p "$DATA_VOLUME"
# The podman-compose path maps the container user to a subuid; keep the scratch
# parent traversable and the data dir writable for local runs. CI (Docker) is
# unaffected because PUID/PGID match the runner user.
chmod 0711 "$WORKDIR"
chmod 0777 "$DATA_VOLUME"

if [ "$SMOKE_DB" = "postgres" ]; then
    if ! grep -Rqs "psycopg" backend/app backend/requirements.txt; then
        echo "PostgreSQL backend is not merged yet (P0.2); skipping PostgreSQL smoke."
        exit 0
    fi
    COMPOSE_FILE=docker-compose.postgres.yml
    export POSTGRES_USER=expenses POSTGRES_PASSWORD="smoke-password-$$"
    export POSTGRES_DB=expenses POSTGRES_FUEL_DB=expenses_fuel PGSSLMODE=disable
else
    COMPOSE_FILE=docker-compose.yml
fi

compose() {
    # Word splitting is intentional: COMPOSE may be "docker compose".
    $COMPOSE -p "$PROJECT" -f "$COMPOSE_FILE" "$@"
}

container_health() {
    "$CONTAINER_ENGINE" inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$1" 2>/dev/null || echo missing
}

cleanup() {
    compose logs --no-color >"$WORKDIR/compose.log" 2>&1 || true
    compose down -v --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$WORKDIR"
}
trap cleanup EXIT
trap 'echo "Smoke test failed; last container logs:"; tail -n 80 "$WORKDIR/compose.log" 2>/dev/null || true' ERR

wait_healthy() {
    local container=$1 status
    for _ in $(seq 1 90); do
        status=$(container_health "$container")
        case "$status" in
            healthy) return 0 ;;
            exited|stopped|missing|unhealthy) ;;
        esac
        sleep 2
    done
    echo "Container $container did not become healthy (last status: ${status:-unknown})."
    compose logs --no-color || true
    return 1
}

wait_ready() {
    for _ in $(seq 1 60); do
        if curl -fsS --max-time 3 "$BASE/api/ready" >/dev/null 2>&1; then
            return 0
        fi
        sleep 1
    done
    echo "GET /api/ready did not return 200."
    return 1
}

api() {
    curl -fsS --max-time 15 -b "$COOKIES" -H "X-App: 1" -H "Content-Type: application/json" "$@"
}

echo "==> building and starting the $SMOKE_DB stack"
compose up -d --build
wait_healthy "$APP_CONTAINER"
wait_ready

echo "==> checking that the image runs as non-root"
uid=$("$CONTAINER_ENGINE" run --rm --entrypoint id "$IMAGE" -u)
if [ "$uid" = "0" ]; then
    echo "Image runs as root (uid 0)."
    exit 1
fi
echo "image uid: $uid"

echo "==> logging in"
curl -fsS --max-time 15 -c "$COOKIES" -H "X-App: 1" -H "Content-Type: application/json" \
    -d "{\"password\":\"$APP_PASSWORD\"}" "$BASE/api/auth/login" >/dev/null
api "$BASE/api/meta" >"$WORKDIR/meta.json"
category_id=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["categories"][0]["id"])' "$WORKDIR/meta.json")

echo "==> adding an expense"
cat >"$WORKDIR/create.json" <<JSON
{"name":"Compose smoke expense","amount":12.34,"currency":"CHF","date":"2026-01-15","category_id":$category_id,"notes":"created"}
JSON
api -d @"$WORKDIR/create.json" "$BASE/api/expenses" >"$WORKDIR/created.json"
expense_id=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$WORKDIR/created.json")

echo "==> editing the expense"
cat >"$WORKDIR/update.json" <<JSON
{"name":"Compose smoke expense (edited)","amount":23.45,"currency":"CHF","date":"2026-01-15","category_id":$category_id,"notes":"edited"}
JSON
api -X PUT -d @"$WORKDIR/update.json" "$BASE/api/expenses/$expense_id" >/dev/null

echo "==> restarting the app and verifying persistence"
compose restart expenses
wait_healthy "$APP_CONTAINER"
wait_ready
api "$BASE/api/expenses?q=Compose%20smoke&limit=10" >"$WORKDIR/list.json"
python3 - "$WORKDIR/list.json" "$expense_id" <<'PY'
import json, sys
items = json.load(open(sys.argv[1]))["items"]
expense_id = int(sys.argv[2])
matches = [e for e in items if e["id"] == expense_id]
assert matches, f"expense {expense_id} missing after restart: {items}"
e = matches[0]
assert e["name"] == "Compose smoke expense (edited)", e
assert abs(float(e["amount"]) - 23.45) < 0.001, e
assert e["notes"] == "edited", e
print("persistence OK:", e["name"], e["amount"])
PY

if [ "$SMOKE_DB" = "postgres" ]; then
    echo "==> stopping PostgreSQL and checking that readiness fails"
    compose stop db >/dev/null
    # Probe /api/ready directly. Container health has a 60s start period and
    # three 30s retries, which can outlast this smoke test even when readiness
    # is already failing.
    code=
    for _ in $(seq 1 45); do
        code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 3 "$BASE/api/ready" || true)
        [ "$code" = "503" ] && break
        sleep 2
    done
    if [ "$code" != "503" ]; then
        echo "/api/ready did not fail after PostgreSQL stopped (last HTTP ${code:-unknown})."
        exit 1
    fi
    echo "readiness correctly fails without the database"
fi

echo "==> checking that the image refuses to start without a writable data dir"
mkdir -p "$WORKDIR/readonly"
chmod 0500 "$WORKDIR/readonly"
if "$CONTAINER_ENGINE" run --rm --name "${APP_CONTAINER}-ro" \
    -e APP_PASSWORD=unused -e DATA_DIR=/data -v "$WORKDIR/readonly:/data:ro,Z" \
    "$IMAGE" >"$WORKDIR/readonly.log" 2>&1; then
    echo "Container unexpectedly started with a read-only data directory."
    exit 1
fi

echo "SMOKE OK ($SMOKE_DB)"
