# Expenses

A self-hosted expense tracker for one household. It runs as a single Docker
container, installs as an offline PWA on a phone, and stores data in SQLite by
default or PostgreSQL.

<p align="center">
  <img src="docs/screenshots/dashboard.png" alt="Dashboard with synthetic demo data" width="49%">
  <img src="docs/screenshots/add-expense.png" alt="Add expense form" width="49%">
</p>

The screenshots use synthetic demo data.

## Features

**Daily tracking**

- Quick add from the phone home screen; works offline and syncs when back online.
- Expenses list with filters, search, bulk edit, saved views, trash/undo and history.
- Shops, payment methods, countries, trips and hometown visits.

**Planning and insight**

- Dashboard and Compare views: spending, categories, countries, shops, income, savings rate, heatmaps and trends.
- Budgets, savings goals, fixed-cost detection, card statements and data checks.
- Fuel log, CSV import/export and printable or e-mailed monthly reports.

**Money**

- CHF/EUR defaults, or choose a different primary and optional secondary currency.
- Single-currency mode for households that only use one currency.
- Historical rates from the ECB. A rate that cannot be resolved is shown as
  unavailable, never silently converted at 1:1.

**Self-hosting**

- SQLite by default; PostgreSQL (local or remote) supported.
- Versioned migrations with verified pre-migration backups, rollback and
  refuse-newer protection.
- Nightly backups, one-command Docker upgrades and optional reverse-proxy login.

## Quick start (Docker, SQLite)

You need Docker with Compose v2.

```bash
git clone https://github.com/piecifra/expenses-tracker.git expenses
cd expenses
cp .env.example .env
# set APP_PASSWORD to a long password
docker compose up -d --build
```

Open <http://localhost:8090>. Data is kept in the `expenses-data` volume. To
keep it in a visible folder, set `DATA_VOLUME=./data` and suitable `PUID`/`PGID`
in `.env` before the first start.

Check that it is healthy:

```bash
docker compose ps
curl -fsS http://localhost:8090/api/health
curl -fsS http://localhost:8090/api/ready
```

`/api/ready` returns 200 only when both databases are migrated and reachable.

## PostgreSQL

```bash
cp .env.example .env
# set APP_PASSWORD and POSTGRES_PASSWORD
docker compose -f docker-compose.postgres.yml up -d --build
```

`POSTGRES_PASSWORD` must use only letters, digits, `-`, `_` or `.`; it is part
of the database URL. The fuel log uses a second database. To move existing
SQLite data, use `python -m app.dbcopy --verify`; see
[docs/UPGRADE.md](docs/UPGRADE.md).

## Configuration

| Variable | Purpose |
| --- | --- |
| `APP_PASSWORD` / `APP_PASSWORD_HASH` | Login. Set one; leaving both empty disables login. |
| `PORT`, `BIND_ADDR` | Published port and bind address. |
| `DATA_VOLUME` | Named volume or host folder for `/data`. |
| `PUID`, `PGID` | Container user for bind-mounted data. |
| `DATABASE_URL`, `FUEL_DATABASE_URL` | SQLite or PostgreSQL URLs. |
| `PROXY_AUTH_HEADER`, `PROXY_AUTH_SECRET` | Optional trusted reverse-proxy login. |
| `FX_ENABLED` | Set `0` to stop exchange-rate downloads. |

The complete list is in [.env.example](.env.example). Runtime data, `.env`,
databases and keys are git-ignored.

## Backups and upgrades

The app creates a consistent backup of both databases every night. Before a
migration it writes a verified backup and rolls back if the upgrade fails; it
refuses to open a database written by a newer version. Upgrade with:

```bash
git pull
docker compose up -d --build
```

See [docs/UPGRADE.md](docs/UPGRADE.md) for restore, rollback and
SQLite → PostgreSQL.

## Login and reverse proxies

Password login is the default; it can be disabled on a trusted network. If a
reverse proxy (for example Caddy + oauth2-proxy/Authelia) authenticates users,
set `PROXY_AUTH_HEADER` and `PROXY_AUTH_SECRET`. The proxy must send the user in
that header and the same secret in `X-Proxy-Secret`. Password login remains a
fallback. See [.env.example](.env.example) and
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Development

Backend:

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r backend/requirements.txt -r backend/requirements-dev.txt
PYTHONPATH=backend pytest backend/tests
```

Frontend:

```bash
cd frontend
npm ci
npm test
npm run check
npm run build
```

The build writes the static frontend to `backend/static`; the Dockerfile does
this automatically. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentation

| Document | Contents |
| --- | --- |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Docker, PostgreSQL, HTTPS/reverse proxy, backups and environment reference |
| [docs/UPGRADE.md](docs/UPGRADE.md) | Upgrades, rollback, restore drills and SQLite → PostgreSQL |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Data model, calculation rules, migrations and auth |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup, tests and pull requests |
| [SECURITY.md](SECURITY.md) | Reporting and security policy |
| [docs/PUBLISHING.md](docs/PUBLISHING.md) | Container image publishing (disabled by default) |
| [CHANGELOG.md](CHANGELOG.md) | Release notes |

## License

MIT. See [LICENSE](LICENSE).
