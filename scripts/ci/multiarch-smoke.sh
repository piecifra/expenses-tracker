#!/usr/bin/env bash
# Smoke-test one platform of the multi-arch image.
#
#   bash scripts/ci/multiarch-smoke.sh expenses:ci-amd64 linux/amd64
#   bash scripts/ci/multiarch-smoke.sh expenses:ci-arm64 linux/arm64
#
# The image must already be loaded into the container engine for that platform
# (`docker buildx build --platform ... --load`). Checks:
#   - the container starts and /api/ready returns 200
#   - the process architecture matches the requested platform
#   - the image runs as a non-root user
#   - login, create, edit and list work through the real HTTP API
#
# Works with Docker (CI) and rootless Podman (local cross-platform checks):
#   CONTAINER_ENGINE=podman bash scripts/ci/multiarch-smoke.sh IMAGE PLATFORM
set -euo pipefail

IMAGE=${1:?usage: multiarch-smoke.sh IMAGE PLATFORM}
PLATFORM=${2:?usage: multiarch-smoke.sh IMAGE PLATFORM}

ENGINE=${CONTAINER_ENGINE:-docker}
case "$PLATFORM" in
    linux/amd64) EXPECT_ARCH=x86_64; DEFAULT_PORT=18091 ;;
    linux/arm64) EXPECT_ARCH=aarch64; DEFAULT_PORT=18092 ;;
    *)
        echo "unsupported platform: $PLATFORM (expected linux/amd64 or linux/arm64)" >&2
        exit 2
        ;;
esac

PORT=${SMOKE_PORT:-$DEFAULT_PORT}
NAME="expenses-multiarch-$$-${PLATFORM//[\/]/_}"
PASSWORD="smoke-password-$$"
WORKDIR=$(mktemp -d "${TMPDIR:-/tmp}/expenses-multiarch.XXXXXX")
DATA="$WORKDIR/data"
COOKIES="$WORKDIR/cookies.txt"
BASE="http://127.0.0.1:$PORT"
STARTED=$(date +%s)

mkdir -p "$DATA"
# The image user (10001) must be able to write the bind mount under rootless
# Podman and on a CI runner.
chmod 0777 "$DATA"

cleanup() {
    "$ENGINE" logs "$NAME" >"$WORKDIR/container.log" 2>&1 || true
    "$ENGINE" rm -f "$NAME" >/dev/null 2>&1 || true
    rm -rf "$WORKDIR"
}
trap cleanup EXIT
trap 'echo "Multi-arch smoke failed; last container logs:"; "$ENGINE" logs "$NAME" 2>/dev/null | tail -n 80 || true' ERR

echo "==> starting $IMAGE for $PLATFORM on port $PORT"
"$ENGINE" run --detach --platform "$PLATFORM" --name "$NAME" \
    --publish "127.0.0.1:$PORT:8000" \
    --volume "$DATA:/data:Z" \
    --env APP_PASSWORD="$PASSWORD" \
    --env DATA_DIR=/data \
    --env BACKGROUND_TASKS=0 \
    --env FX_ENABLED=0 \
    --env TZ=UTC \
    "$IMAGE" >/dev/null

wait_ready() {
    local status
    for _ in $(seq 1 120); do
        if curl -fsS --max-time 3 "$BASE/api/ready" >/dev/null 2>&1; then
            return 0
        fi
        status=$("$ENGINE" inspect --format '{{.State.Status}}' "$NAME" 2>/dev/null || echo missing)
        if [ "$status" = "exited" ] || [ "$status" = "missing" ]; then
            echo "Container exited before /api/ready became available (status: $status)."
            return 1
        fi
        sleep 1
    done
    echo "GET /api/ready did not return 200 within 120s."
    return 1
}

echo "==> waiting for /api/ready"
wait_ready

echo "==> checking platform and non-root user"
arch=$("$ENGINE" exec "$NAME" uname -m)
if [ "$arch" != "$EXPECT_ARCH" ]; then
    echo "Container architecture is $arch, expected $EXPECT_ARCH for $PLATFORM."
    exit 1
fi
uid=$("$ENGINE" exec "$NAME" id -u)
if [ "$uid" = "0" ]; then
    echo "Image runs as root (uid 0)."
    exit 1
fi
echo "platform: $PLATFORM ($arch), image uid: $uid"

api() {
    curl -fsS --max-time 15 -b "$COOKIES" -H "X-App: 1" -H "Content-Type: application/json" "$@"
}

echo "==> logging in"
curl -fsS --max-time 15 -c "$COOKIES" -H "X-App: 1" -H "Content-Type: application/json" \
    -d "{\"password\":\"$PASSWORD\"}" "$BASE/api/auth/login" >/dev/null
api "$BASE/api/meta" >"$WORKDIR/meta.json"
category_id=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["categories"][0]["id"])' "$WORKDIR/meta.json")

echo "==> adding an expense"
cat >"$WORKDIR/create.json" <<JSON
{"name":"Multi-arch smoke expense","amount":12.34,"currency":"CHF","date":"2026-01-15","category_id":$category_id,"notes":"created"}
JSON
api -d @"$WORKDIR/create.json" "$BASE/api/expenses" >"$WORKDIR/created.json"
expense_id=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$WORKDIR/created.json")

echo "==> editing the expense"
cat >"$WORKDIR/update.json" <<JSON
{"name":"Multi-arch smoke expense (edited)","amount":23.45,"currency":"CHF","date":"2026-01-15","category_id":$category_id,"notes":"edited"}
JSON
api -X PUT -d @"$WORKDIR/update.json" "$BASE/api/expenses/$expense_id" >/dev/null

echo "==> verifying the API round-trip"
api "$BASE/api/expenses?q=Multi-arch%20smoke&limit=10" >"$WORKDIR/list.json"
python3 - "$WORKDIR/list.json" "$expense_id" <<'PY'
import json
import sys

items = json.load(open(sys.argv[1]))["items"]
expense_id = int(sys.argv[2])
matches = [expense for expense in items if expense["id"] == expense_id]
assert matches, f"expense {expense_id} missing after edit: {items}"
expense = matches[0]
assert expense["name"] == "Multi-arch smoke expense (edited)", expense
assert abs(float(expense["amount"]) - 23.45) < 0.001, expense
assert expense["notes"] == "edited", expense
print("API round-trip OK:", expense["name"], expense["amount"])
PY

size_bytes=$("$ENGINE" image inspect --format '{{.Size}}' "$IMAGE")
elapsed=$(( $(date +%s) - STARTED ))
echo "MULTIARCH_SMOKE_OK platform=$PLATFORM image=$IMAGE size_bytes=$size_bytes smoke_seconds=$elapsed uid=$uid arch=$arch"
if [ -n "${SMOKE_RESULT_FILE:-}" ]; then
    printf '{"platform":"%s","image":"%s","size_bytes":%s,"smoke_seconds":%s,"uid":%s,"arch":"%s"}\n' \
        "$PLATFORM" "$IMAGE" "$size_bytes" "$elapsed" "$uid" "$arch" >>"$SMOKE_RESULT_FILE"
fi
