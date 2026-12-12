# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [2.3.0] - 2026-12-12

First public release. Database schema: main v11, fuel v4.

### Added

- **Dashboard range:** defaults to the last 12 months; long-range charts now
  start with the full selected period visible instead of a 13-month sliding
  window.
- **Trusted reverse-proxy login:** optional `PROXY_AUTH_HEADER` +
  `PROXY_AUTH_SECRET` support for Caddy/Authelia (or another forward-auth
  proxy), with password login kept as a fallback.
- **Checks:** flags similar shop-name variants (partial or plural
  spellings) and links to the affected expenses for review.

- **Unavailable FX rates (main v11, fuel v4)**: a missing exchange rate is a
  first-class state instead of a silent 1:1 number. Expenses, income,
  allocations and fuel rows are still saved with their original amount and
  currency; when the rate for their payment date cannot be resolved their
  canonical `amount_chf`/`amount_eur` (fuel `total_chf`/`total_eur`) are stored
  as NULL. Every read surface returns `null` for an unconverted value and adds
  `<field>_unavailable: true` plus `fx_missing` (`base`, `quote`, `date`);
  responses that aggregate converted values carry `fx_unavailable`
  (`count` plus the affected `rows`) and totals/charts exclude those rows
  visibly. `GET /api/fx` with `base`/`quote` now returns `available` (`false`
  with `rate: null`, `source: "unavailable"` and HTTP 200 when missing); the
  legacy no-parameter response is byte-for-byte unchanged. New
  `POST /api/fx/retry` re-fetches rates and fills previously unavailable
  conversions for expenses, income and fuel (optionally limited with
  `{"ids": [...]}`), rebuilds the repaired expenses' allocations and reports
  what is still unavailable. CSV exports keep the original amount and
  currency, leave converted CHF/EUR columns empty rather than `0.00`, and end
  with an `FX Status` (`ok`/`unavailable`) column that imports accept and
  ignore; the HTML report shows `–`, an
  "N amount(s) excluded — exchange rate unavailable" note and the dated
  affected rows. Writes and CSV
  imports never reject or drop a row for a missing rate; imports add a
  per-line "conversion pending" warning. The UI shows the original amount, a
  per-row marker and a Retry banner, and the offline queue treats such a save
  as a success. Main v11 makes `fx_chf_eur`,
  `amount_chf` and `amount_eur` nullable on `expenses` and `income`, and the
  canonical amounts nullable on `daily_allocation`; fuel v4 makes
  `fx_chf_eur`, `total_chf` and `total_eur` nullable on `fillups`. Every row
  and existing value is preserved. No new environment variable.
- **Configurable currencies (main v10, fuel v3)**: Settings › Currencies
  chooses a required primary and an optional secondary currency from the 30
  currencies supplied by the ECB/Frankfurter feed, exposed through
  `GET`/`PUT /api/settings/currencies` and included in `/api/meta`. Leaving the
  secondary empty runs single-currency mode: the currency switch, the Expenses
  second-currency column and the paid-in-primary/secondary chart are hidden,
  and new expenses, fuel, income, budgets and goals use the primary without a
  selector. Existing installs keep CHF + EUR. Every expense and income row
  keeps its recorded currency and canonical `amount_chf`/`amount_eur`; fuel rows
  keep `total_chf`/`total_eur`; all use the payment-date rate;
  changing the pair never rewrites expenses, fuel, allocations, budgets, goals
  or historical rates. Display endpoints accept `ccy=` for the configured pair.
  Main v10 rebuilds `expenses`/`income`/`budgets`/`goals` without the old
  CHF/EUR CHECK and adds `fx_rates_ccy`; fuel v3 does the same for `fillups`.
  No new environment variable is required: `FX_ENABLED` and `DEFAULT_FX` keep
  their existing meaning.
- **Q1 saved expense views**: Expenses gains a **Views** menu (desktop and
  phone) to save, apply, rename, delete and reorder named filter, search, sort
  and trip-grouping states, persisted server-side under the
  `saved_expense_views` settings key through
  `GET`/`PUT /api/settings/saved-expense-views` (short alias
  `/api/settings/saved-views`). The list is capped at 20 with trimmed,
  case-insensitively unique 1–40 character names, validated atomically with
  no partial writes; stale category/payment-method/trip references are skipped
  at apply time with a dismissible non-blocking notice. No schema change.
- **Q2 comparison API**: `GET /api/stats/compare` compares two periods (months,
  custom ranges, year-over-year) through the canonical stats layer, returning
  period day counts, KPIs (total, per-day, distinct payments, average ticket),
  per-category A/B values and a cent-exact waterfall with an explicit rounding
  residual. `GET /api/expenses` gains a validated `basis=paid|spread` mode with
  `excl_travel` / `excl_rent` and stats-attributed category filtering so
  drill-downs reproduce the comparison population; spread rows expose their
  in-period allocated amount. No schema change.
- **Q2 Compare UI**: Dashboard gains URL-addressable **Overview / Compare**
  subtabs (no new top-level or mobile destination). Compare selects two months,
  custom ranges with a match-length helper, or the same dates last year, with
  presets for this month and the last 30/90 days. It shows per-day-normalised
  KPIs, a cent-exact category waterfall, a category dumbbell (top 12 plus a
  non-drillable "Other" on phones) and visible table equivalents. Chart and
  keyboard-accessible table drill-downs open Expenses with the same
  category/date population, basis, trip attribution and travel/rent exclusions;
  spread drill-downs state when full payment amounts cannot reproduce an
  allocated total. Home's "What changed" card links into Compare.
- **PostgreSQL backend** with a portable data-access layer. `DATABASE_URL` and
  `FUEL_DATABASE_URL` accept `sqlite:` and `postgresql:` URLs; legacy
  `DB_PATH`/`GAS_DB_PATH` are still honoured. TLS is configured with `PGSSLMODE`
  or `sslmode` in the URL, and credentials are redacted from logs and readiness
  output.
- **Safe migration framework** shared by both backends:
  `schema_migrations(version, name, backend, checksum, applied_at)` plus SQLite
  `PRAGMA user_version` compatibility, transactional per-version upgrades,
  verified pre-migration backups, refuse-newer behaviour and baseline handling
  for existing databases.
- **`python -m app.migrate status|upgrade|backup|check`** operator CLI, and
  **`python -m app.dbcopy`** to copy SQLite data into PostgreSQL with
  `--dry-run`, `--force` and `--verify` (per-table counts and deterministic
  content checksum; identity sequences advance only after verification).
- **Expense trash, undo and audit history** (schema v9):
  - `DELETE /api/expenses/{id}` and bulk delete are now soft deletes; normal
    reads, search, statistics, fixed-cost detection, checks, reports and CSV
    exports exclude trashed rows.
  - New `GET /api/expenses/trash`, restore, bulk restore, permanent delete,
    empty-trash and per-expense history endpoints.
  - `audit_log` records `create`, `update`, `delete` and `restore` with old/new
    JSON snapshots; `expense_id_seq` prevents a permanently deleted id from
    being reused. Offline `client_id` values and all fields survive
    delete/restore.
  - UI: delete shows an **Undo** toast; **Recently deleted** supports restore,
    permanent delete and empty trash; an expandable **History** shows old → new
    values.
- **Default payment method** setting, exposed in the API, the Add form and the
  offline quick-add queue.
- **Ordered country catalog** in Settings: rename, reorder, mark quick or
  "Other", free-text values, and bulk clear.
- **Docker/Compose packaging**: non-root image (`UID/GID 10001`), health check on
  `/api/ready`, `docker-compose.yml` (SQLite), `docker-compose.postgres.yml`
  (PostgreSQL 16, separate fuel database, health-gated startup) and
  `docker-compose.https.yml` (Caddy).
- **Multi-architecture images**: one Dockerfile builds `linux/amd64` and
  `linux/arm64`; a single OCI image index can be assembled without a registry
  push. CI builds and smokes both platforms.
- **Security baseline**: CSP, HSTS on HTTPS, `X-Frame-Options`, `nosniff`,
  `Referrer-Policy`, `Permissions-Policy`, per-IP login throttling, optional
  password mode and the `X-App: 1` CSRF header for state-changing requests.
- **CI** for SQLite and PostgreSQL tests, the migration/upgrade matrix,
  front-end check/unit/build, Playwright + axe, compose smoke, multi-arch
  build/smoke and gitleaks over the tree and history.
- **Open-source files**: MIT `LICENSE`, `SECURITY.md`, `CODE_OF_CONDUCT.md`,
  issue/PR templates, `.gitleaks.toml`, publishing and security docs.
- **Documentation set**: this changelog, `README.md`, `CONTRIBUTING.md`,
  `docs/ARCHITECTURE.md`, `docs/DEPLOYMENT.md` and `docs/UPGRADE.md`, including
  the preserved calculation rules and the synthetic-data screenshot path.
- **Front-end test harness**: Vitest + Testing Library and a Playwright smoke
  suite covering login, add/edit/list, accessibility, delete → undo and trash
  restore.

### Changed

- A generic currency pair with no stored, nearest or fetchable rate is now
  reported as unavailable; it never falls back to 1:1 or to `DEFAULT_FX`.
  `DEFAULT_FX` remains only the last-resort CHF/EUR rate, so the historical
  CHF/EUR behaviour and all of its numbers are unchanged. Converted totals and
  charts exclude unavailable rows and label the result incomplete instead of
  including a fabricated value; the HTML report prints `–` for the affected
  values with the same note and dated affected rows. CSV exports gain the
  `FX Status` column described above while their existing columns keep their
  meaning for rows that do have a rate.
- **Breaking API change:** `DELETE /api/expenses/{id}` now moves the expense to
  the trash instead of destroying it. Permanent deletion requires the explicit
  `DELETE /api/expenses/{id}/permanent` call. Clients that relied on immediate
  destruction must switch endpoints.
- A CSV import in **replace** mode moves the previous live expenses to the trash
  (with `delete` audit entries) instead of destroying them.
- The Docker image now runs as a non-root user by default. Existing NAS bind
  mounts must set `PUID`/`PGID` (and `DATA_VOLUME=./data`) to match the host
  folder owner.
- The compose default data location is the named volume `expenses-data`.
  Existing installs that used `./data` must set `DATA_VOLUME=./data` before the
  first start with these files, or the app will start with an empty volume.
- The application now refuses to start against a database written by a newer
  schema instead of attempting a downgrade.
- No intentional change to the documented calculation rules (paid/spread, FX,
  trips, projections, fuel). The rules are preserved in
  `docs/ARCHITECTURE.md` and the regression suite.

### Fixed

- Converted expense, income, fuel and aggregate values no longer fall back to a
  CHF/EUR number labelled as the display currency or to a 1:1 rate when the
  exchange rate is missing. The value is shown as unavailable and the affected
  row/total is marked incomplete.
- `dbcopy` migrates a stale SQLite snapshot before copying, resets PostgreSQL
  identity sequences only after successful verification, and leaves the target
  unchanged when a forced copy fails.
- Readiness reports a clear 503 while either database is unreachable or still
  migrating, without leaking connection details.
- PostgreSQL test and migration jobs run the same suite as SQLite; environment
  variables no longer leak between the two modes.
- Front-end lint/format baseline and accessibility issues found by axe in the
  smoke suite.
- Docker health checks use readiness (not just liveness), so a container is not
  marked healthy before the schema is ready.
- The bundled compose files pass `HSTS_*`, `LOGIN_*`, `EXPORTS_DIR` and
  `REPORTS_DIR` from `.env` to the app, matching the documented environment
  reference.
- Compose bind mounts now use the SELinux `:Z` relabel option (a no-op on
  systems without SELinux), so the documented rootless Podman path works on
  SELinux hosts; the compose smoke's read-only data-dir check uses the same
  labeling.

### Security

- Added the browser security headers, HSTS-on-HTTPS behaviour, login throttling
  and the proxy header contract described in `docs/DEPLOYMENT.md`.
- Database URLs and passwords are redacted from logs and `/api/ready` output.
- The image build and CI check that no application secret is baked into image
  history or config; gitleaks scans the tree and full history.
- Registry publishing remains disabled pending explicit maintainer approval; no
  registry credentials are present in the repository or CI.
