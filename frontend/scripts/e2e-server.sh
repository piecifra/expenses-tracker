#!/usr/bin/env bash
# Build the frontend and serve the real app for Playwright with a disposable,
# seeded SQLite database. No APP_PASSWORD is set, so the app runs login-less.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PORT="${E2E_PORT:-8123}"
DATA_DIR="${E2E_DATA_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/expenses-e2e.XXXXXX")}"

if [[ -z "${E2E_SKIP_BUILD:-}" ]]; then
  (cd "$ROOT/frontend" && npm run build >/dev/null)
fi

rm -rf "$DATA_DIR"
mkdir -p "$DATA_DIR"

# Never inherit a password from the developer's shell: e2e runs login-less.
unset APP_PASSWORD APP_PASSWORD_HASH
export DATA_DIR DB_PATH="$DATA_DIR/expenses.db" GAS_DB_PATH="$DATA_DIR/gas.db"
export FX_ENABLED=0 BACKGROUND_TASKS=0 TZ=Europe/Zurich
export STATIC_DIR="$ROOT/backend/static"

cd "$ROOT/backend"
python3 - <<'PY'
import os

from app.db import connect, migrate

conn = connect(os.environ["DB_PATH"])
try:
    migrate(conn)  # creates the schema and the default categories/payment methods
    if conn.execute("SELECT COUNT(*) FROM expenses").fetchone()[0] == 0:
        category_id = conn.execute("SELECT id FROM categories WHERE name = 'Groceries'").fetchone()[0]
        payment_method_id = conn.execute("SELECT id FROM payment_methods WHERE name = 'Cash'").fetchone()[0]
        with conn:
            conn.execute(
                """
                INSERT INTO expenses
                  (name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur,
                   category_id, payment_method_id, country)
                VALUES ('Alpine Market', 12.34, 'CHF', '2026-09-30', 1.07, 12.34, 13.20, ?, ?, 'CH')
                """,
                (category_id, payment_method_id),
            )
finally:
    conn.close()
PY

exec python3 -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --log-level warning