# Contributing

Thanks for helping with Expenses. This is a small self-hosted app with a
deliberately simple stack: FastAPI + raw SQL on the backend, Svelte 5 on the
front end, and one Docker image. Contributions that keep it understandable and
repairable by one person are preferred over clever abstractions.

By participating you agree to the [Code of Conduct](CODE_OF_CONDUCT.md). For
security issues, follow [SECURITY.md](SECURITY.md); do not open a public issue.

## 1. Prerequisites

| Tool | Version used by CI | Notes |
|---|---|---|
| Python | 3.12 | The image is `python:3.12-slim-bookworm`. |
| Node.js | 22 | The image builds with `node:22-alpine`. |
| npm | 10+ | Comes with Node 22. |
| Git | any recent |  |
| Docker + Compose | current | Optional for unit tests; required for the compose/multi-arch smoke jobs. |

PostgreSQL 16 is optional locally and required before a database change is
considered finished. The CI service and compose example both use
`postgres:16`.

## 2. Backend setup

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest -q
```

The test suite sets its own temporary `DATA_DIR`, disables background jobs and
FX, and uses a frozen "today" for deterministic calculations. You do not need a
database file or a `.env` to run it.

Run the API on <http://localhost:8000>:

```bash
cd backend
APP_PASSWORD=dev DATA_DIR=./data python -m uvicorn app.main:app --reload
```

`STATIC_DIR` defaults to `backend/static`; until you build the front end, the
API works but the SPA route returns `Front end not built`.

### PostgreSQL test run

Start a throwaway server (or use an existing one) and point the test harness at
two databases it may create templates in:

```bash
docker run --rm -d --name expenses-pg \
  -e POSTGRES_USER=expenses -e POSTGRES_PASSWORD=expenses \
  -e POSTGRES_DB=expenses -p 5432:5432 postgres:16

docker exec -it expenses-pg psql -U expenses -d expenses \
  -c 'CREATE DATABASE expenses_test' \
  -c 'CREATE DATABASE expenses_fuel_test'

cd backend
TEST_DATABASE_URL=postgresql://expenses:expenses@127.0.0.1:5432/expenses_test \
TEST_FUEL_DATABASE_URL=postgresql://expenses:expenses@127.0.0.1:5432/expenses_fuel_test \
python -m pytest -q
```

The fixtures create and drop their own databases for isolation, so the role
needs `CREATEDB` (the default `POSTGRES_USER` is a superuser). With the
variables unset the suite runs on SQLite. A PostgreSQL-only local run can use
`DATABASE_URL`/`FUEL_DATABASE_URL` instead of the `TEST_*` pair, but an
explicit `TEST_*` pair is clearer and is what CI uses.

## 3. Front-end setup

```bash
cd frontend
npm ci
npm run dev          # http://localhost:5173, /api proxied to :8000
```

`npm run build` writes the production bundle to `backend/static/`, which is the
directory FastAPI serves. There is no separate production front-end server.

Front-end checks (run all of them before a pull request; CI runs the check,
unit, build and Playwright steps):

```bash
cd frontend
npm run check          # svelte-check
npm run lint           # ESLint
npm run format:check   # Prettier
npm test               # Vitest, one run
npm run build
```

Formatting is Prettier with `printWidth: 120`, single quotes and trailing
commas; run `npm run format` before committing. Do not add a second UI
framework, a CSS-in-JS runtime or a chart library other than the already
lazy-loaded ECharts.

### Browser smoke tests

Playwright drives the real built app with a disposable, seeded SQLite database
and no password:

```bash
cd frontend
npx playwright install --with-deps chromium   # once per machine
npm run test:e2e
```

The web server command is `frontend/scripts/e2e-server.sh`; it builds the app,
creates a temp data directory, seeds a generic expense and starts uvicorn on
port 8123. Set `E2E_SKIP_BUILD=1` to reuse an existing build and
`E2E_PORT` to change the port. The suite includes an axe accessibility scan,
the login-less shell, add/edit/list, countries, the default payment method,
delete→undo and trash restore. Keep the seed data synthetic — never commit a
real database or screenshots containing personal data.

## 4. Docker and compose checks

The CI jobs validate the compose files and run both stacks end to end:

```bash
APP_PASSWORD=smoke POSTGRES_PASSWORD=smoke APP_DOMAIN=expenses.example.test \
  docker compose -f docker-compose.yml config -q
APP_PASSWORD=smoke POSTGRES_PASSWORD=smoke APP_DOMAIN=expenses.example.test \
  docker compose -f docker-compose.postgres.yml config -q
APP_PASSWORD=smoke POSTGRES_PASSWORD=smoke APP_DOMAIN=expenses.example.test \
  docker compose -f docker-compose.yml -f docker-compose.https.yml config -q
APP_PASSWORD=smoke POSTGRES_PASSWORD=smoke APP_DOMAIN=expenses.example.test \
  docker compose -f docker-compose.postgres.yml -f docker-compose.https.yml config -q

bash scripts/ci/compose-smoke.sh                 # SQLite
SMOKE_DB=postgres bash scripts/ci/compose-smoke.sh
```

The smoke script checks health/readiness, a login and add/edit/list round trip,
restart persistence and (on PostgreSQL) readiness when the database is down.
Multi-arch build and smoke commands are in
[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md#8-supported-platforms-and-multi-arch-builds);
they are CI-only unless you have buildx and, for arm64 on amd64, QEMU.

## 5. Coding style

### Backend

- Python 3.12, standard library first. The runtime dependencies are FastAPI,
  uvicorn, httpx, python-multipart, tzdata and psycopg; keep it that way unless
  there is a strong reason.
- **No ORM.** Use the `Connection` abstraction and parameterized SQL. SQLite
  and PostgreSQL must both work for every query; use the dialect helpers for
  placeholders, upserts and case-insensitive comparisons.
- Dates and timestamps are ISO-8601 `TEXT`; booleans are `INTEGER` 0/1; amounts
  are floating point. This is a deliberate cross-backend contract — see
  [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#why-dates-are-text-and-booleans-are-integers).
  Do not introduce driver-side date/boolean conversion.
- One connection per request via the `get_db`/`get_fuel_db` dependencies. Use
  `with conn.transaction():` for multi-statement writes.
- API request/response models live in `app/models.py`; keep JSON field names
  `snake_case` and stable. The front end depends on them.
- Errors should be actionable and must not leak connection URLs, passwords or
  filesystem paths. Use `redact_url`/`redact_text` when logging a URL.
- Type hints on new public functions; no need to annotate every local.
- Add tests next to the behaviour: logic in `test_logic.py`-style modules, API
  in `test_api.py` or a focused file, migrations in `test_*migrat*` /
  `test_*upgrade*`.

### Front end

- Svelte 5 with runes. Keep shared state in `src/lib/state.svelte.js`; pages
  should not invent a second global store.
- Prettier + ESLint are the source of truth. Native buttons, links and
  `<details>` are preferred for accessibility; do not add a component library.
- All user-facing strings are English; the app does not currently ship an i18n
  layer. Keep currency/date formatting in `src/lib/format.js`.
- Charts load through `src/lib/echarts.js` (lazy). Do not import ECharts
  eagerly into a page.
- Keyboard access and visible focus are part of the definition of done. The
  Playwright smoke test runs axe on the main screens.

## 6. Database and migration rules

These are non-negotiable because a self-hoster upgrades in place:

1. **Never edit a released migration.** `schema.sql` and `schema_v2.sql` …
   `schema_v10.sql` are historical. A fix is a new `schema_v<N+1>.sql` plus a
   new migration entry.
2. Bump the logical version for both backends. SQLite uses the shared file;
   PostgreSQL uses its baseline (`schema_pg_v8.sql`) and a backend-specific
   `schema_pg_v9.sql` when the SQL is not portable. `db/pg_migrations.py` maps
   the version; keep the numbers aligned.
3. Every migration must be **transactional** and must work on an existing
   database with realistic data, not only on a fresh one. Add an upgrade test
   that starts at `v(N-1)` with fixture rows and asserts the post-upgrade data.
4. Every migration must be **backed up and rollback-tested**. A failing
   migration rolls back; the verified `*-premigrate-v<N>-*` backup stays in
   `BACKUP_DIR` and is never pruned.
5. Update `dbcopy` when the schema changes: a new table goes into `MAIN_ORDER`
   or `FUEL_ORDER` in the right place, `--verify` covers it, and a fidelity
   test proves ids/values survive the copy.
6. Refuse-newer behaviour must not regress: a database written by a newer image
   is rejected before any write.
7. Never run destructive SQL (`DROP`, `DELETE`, `ALTER`) against a real
   database in a test or script. Tests use temp directories or throwaway
   PostgreSQL databases.

The migration framework, backup verification and `dbcopy` design are described
in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#3-schema-and-migrations).

## 7. Changelog discipline

The project follows [Keep a Changelog](https://keepachangelog.com/) and
[Semantic Versioning](https://semver.org/).

- Add every user-visible change to `CHANGELOG.md` under `## [Unreleased]`, in
  `Added`, `Changed`, `Fixed` or `Security`.
- Call out database/schema changes, backup/copy/rollback implications and any
  intentional change to a calculation rule (see the table in
  `docs/ARCHITECTURE.md`). A calculation change without a changelog entry and a
  test is a bug.
- On release, rename `Unreleased` to `## [x.y.z] — YYYY-MM-DD`, newest first.

## 8. Pull-request checklist

Copy this into the PR description and tick it honestly:

- [ ] The change is focused; unrelated refactors are separate commits.
- [ ] `python -m pytest -q` passes on SQLite.
- [ ] The same suite passes on PostgreSQL (`TEST_DATABASE_URL` /
      `TEST_FUEL_DATABASE_URL` set).
- [ ] `npm run check`, `npm run lint`, `npm run format:check`, `npm test` and
      `npm run build` pass in `frontend/`.
- [ ] `npm run test:e2e` passes for UI changes, and a screenshot/recording is
      attached when the change is visual.
- [ ] A schema change has an upgrade test (old version + realistic data) and a
      backup/rollback test on both backends.
- [ ] `dbcopy` and `--verify` cover any new table/column.
- [ ] `CHANGELOG.md` has an `Unreleased` entry; docs are updated
      (`README`, `docs/ARCHITECTURE`, `docs/DEPLOYMENT`, `docs/UPGRADE`) when
      behaviour or commands changed.
- [ ] No secrets, real names, hostnames, account numbers, real financial data or
      personal paths are in code, fixtures, screenshots or commit messages.
      gitleaks runs in CI over the tree and history.
- [ ] Compose files still validate; `scripts/ci/compose-smoke.sh` passes if the
      change touches Docker, env vars, startup or the database layer.

## 9. Commits and review

- Use [Conventional Commits](https://www.conventionalcommits.org/):
  `feat(expenses): …`, `fix(dbcopy): …`, `docs(upgrade): …`,
  `test(db): …`, `chore(ci): …`.
- One logical change per commit. Do not mix formatting churn with behaviour.
- Database/migration changes need review by a different engineer than the author
  (the project's review tasks route this explicitly).
- Push to a feature branch and open a PR. Do not push directly to `master`; the
  release candidate and integration work are merged by the maintainer.
- Keep generated files out of the repository unless CI regenerates and checks
  them. Do not commit `node_modules/`, `.venv/`, `data/`, `backend/static/`,
  Playwright reports or database dumps.

## 10. Getting help

- Read [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for how the pieces fit and
  the calculation rules, [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) for
  operations and security, and [`docs/UPGRADE.md`](docs/UPGRADE.md) for
  migration/rollback.
- For a bug, include the version (`VERSION` or `/api/health`), the deployment
  type (SQLite/PostgreSQL, Docker/source, proxy) and the relevant log lines with
  secrets removed.
- For a security report, use the private channel in [SECURITY.md](SECURITY.md).
