# Architecture

Expenses is a single-user, self-hosted expense tracker. One container serves the
API and the built front end, and keeps its data in one directory: SQLite by
default, PostgreSQL for larger or shared deployments. The design goal is a small,
boring system that a single person can run and repair without an ORM, a job
queue or an external service.

```
                    ┌────────────────────────────────────────────────────┐
  browser / PWA ───▶│ uvicorn + FastAPI                                  │
  (HTTPS via proxy) │  /api/*        JSON API, cookie session             │
                    │  everything    built Svelte SPA (static files)      │
                    │  background    backups, CSV export, report, FX      │
                    └───────────────┬────────────────────┬───────────────┘
                                    │                    │
                          ┌─────────▼─────────┐  ┌───────▼────────┐
                          │ main database     │  │ fuel database  │
                          │ expenses.db / PG  │  │ gas.db / PG    │
                          └─────────┬─────────┘  └───────┬────────┘
                                    └────────┬───────────┘
                                    ┌────────▼────────┐
                                    │ /data volume    │
                                    │ backups, exports│
                                    │ reports, key    │
                                    └─────────────────┘
```

The two databases are deliberately separate: the fuel log has its own schema
and version counter, so a fuel-log change can never hold the expense database
hostage, and vice versa. Both live on the same `/data` volume, so one backup or
volume snapshot covers the whole installation.

## 1. Repository map

```
backend/
  app/
    main.py            FastAPI app, security middleware, SPA fallback
    config.py          environment contract (one Settings object)
    currencies.py      static currency catalog, settings keys and mode rules
    auth.py            optional password login, signed session cookie, throttling
    db/                portable data-access layer and migration framework
    schema*.sql        append-only SQLite migrations (v1 … v11)
    schema_pg_v*.sql   PostgreSQL baselines and backend-specific migrations
    routes_data.py     expenses, imports/exports, settings, countries, backups
    routes_gas.py      fuel log API
    routes_misc.py     health/readiness, auth, report, alerts, metadata
    routes_more.py     shops, statements, goals, checks, stats extras
    routes_plan.py     budgets, fixed costs, income, forecast, plan
    allocation.py      paid/spread daily allocation
    stats.py           summaries, period maths, projections
    fixed.py           recurring-payment detection
    insights.py        alerts and unusual-spend checks
    importer.py        CSV import/export (expenses, income, fuel)
    report.py          monthly HTML/PDF-ready report and e-mail
    tasks.py           background thread: backups, exports, report, FX
    migrate.py         operator CLI: status | upgrade | backup | check
    dbcopy.py          SQLite → PostgreSQL copy tool
  tests/               pytest: logic, API, migrations, PostgreSQL, security
frontend/
  src/pages/           one Svelte page per screen
  src/components/      shared expense form, chart, list, history, …
  src/lib/             API client, hash router, state, formatting
  e2e/                 Playwright smoke tests (incl. axe)
docker-compose*.yml    SQLite, PostgreSQL and HTTPS overlays
scripts/ci/            compose smoke, multi-arch smoke, OCI index check
docs/                  deployment, upgrade, publishing and security notes
```

## 2. Data-access layer

There is **no ORM**. The application has a few hundred hand-written SQL
statements; a thin DB-API wrapper keeps them portable without rewriting every
call site.

- `backend/app/db/api.py` defines `Database`, `Connection`, `Cursor`, `Row` and
  the error types. A `Connection` is short lived: one per request/job.
- `backend/app/db/sqlite.py` and `postgres.py` implement the same interface on
  `sqlite3` and `psycopg` 3. `Database.from_url()` picks the backend from the
  URL scheme (`sqlite:` or `postgresql:`).
- A `Row` supports both `row["column"]` and `row[0]`, so old SQLite code kept
  working while PostgreSQL was added. Iteration keeps yielding values, which
  preserves patterns such as `dict(two_column_rows)`.
- `insert()` returns the new integer id. SQLite uses `lastrowid`; PostgreSQL
  overrides it with `INSERT … RETURNING id`.
- `transaction()` gives an explicit boundary. Nested blocks use savepoints on
  both backends; PostgreSQL maps the same interface onto a real transaction.
  Migrations run one transaction per version, including the history row.
- Dialect helpers cover only the differences the app actually uses:
  placeholders (`?` rewritten to `%s`), identifier quoting, portable `UPSERT`,
  `LOWER()` comparisons and LIKE, and UTC timestamps. PostgreSQL-specific SQL
  lives behind a dialect object rather than in route code.
- URLs are parsed and redacted in `db/urls.py`; connection URLs (and passwords)
  never appear in logs or in `/api/ready` output.

The MySQL extension point is the same interface: a new `Connection`/`Database`
pair plus dialect rules, with no changes to route code. It is not implemented.

### Why dates are text and booleans are integers

Both backends store dates and timestamps as ISO-8601 `TEXT` and booleans as
`INTEGER` 0/1. Amounts are floating-point `DOUBLE PRECISION` (`REAL` in SQLite).

This is deliberate, not a missing normalization step:

- SQLite has no native date or boolean type; it already stored text and
  integers. Keeping the same representation in PostgreSQL means the API
  responses, CSV exports and calculation code do not change per backend.
- ISO dates sort lexicographically and compare correctly in SQL. No driver-side
  date objects, timezones or implicit conversions are involved.
- A database copied from SQLite to PostgreSQL keeps every value byte-for-byte,
  which is what `dbcopy --verify` checks.
- Existing code and the regression suite encode the original spreadsheet
  semantics; changing types would risk cent-level differences.

The trade-off is that the database itself does not validate date strings. The
application validates input at the API boundary and the migration tests check
realistic v8 data. This is documented in `db/postgres.py` so a future
contributor does not "fix" it casually.

## 3. Schema and migrations

### Main database

The original database used `PRAGMA user_version` and the main schema is
now at **logical version 11**:

| Version | Change |
|---|---|
| 1–8 | Original schema and the legacy feature migrations (categories, trips, spread allocations, income, goals, statements, …) |
| 9 | `expenses.deleted_at` (soft delete), `audit_log`, `expense_id_seq` high-water table |
| 10 | Rebuilds `expenses`, `income`, `budgets` and `goals` without the old `CHECK (currency IN ('CHF','EUR'))`; adds `fx_rates_ccy(date, base, quote, rate, source)` for non-CHF/EUR pairs. The historical `fx_rates` table is untouched. |
| 11 | Makes `expenses.fx_chf_eur`/`amount_chf`/`amount_eur`, `income.fx_chf_eur`/`amount_chf`/`amount_eur` and `daily_allocation.amount_chf`/`amount_eur` nullable, so a row whose payment-date rate is unavailable can be stored with NULL conversions. Rows and every existing value are preserved. |

The SQLite files `schema.sql`, `schema_v2.sql` … `schema_v11.sql` are
**append-only**. A released migration is never edited; a correction is a new
version. `schema_migrations(version, name, backend, checksum, applied_at)` is
the source of truth in both backends, and SQLite's `PRAGMA user_version` is
kept in sync for compatibility with existing databases and tools.

SQLite cannot drop a `CHECK` constraint, so v10 copies `daily_allocation` and
`goal_contributions` aside, rebuilds the four currency-checked tables with every
row and index, recreates the children and restores their rows. PostgreSQL drops
the four CHF/EUR checks in place; rows, indexes and identity columns are
untouched.
Both backends add `fx_rates_ccy` with primary key `(date, base, quote)` and an
index on `(base, quote, date)`.

v11 only removes the NOT NULL constraint from the canonical rate and amount
columns: SQLite rebuilds `expenses`, `income` and `daily_allocation` with every
row, index and foreign key, while PostgreSQL drops the constraints in place.
The migration rewrites no amount, rate or row, and every non-NULL canonical
value survives unchanged.

`backend/app/db/pg_migrations.py` defines a PostgreSQL baseline at logical v8,
a PostgreSQL-specific v9 that uses a native identity column, a v10 that drops
the currency constraints in place and a v11 that drops the canonical NOT NULL
constraints in place. Versions newer than the baseline use a
backend-specific SQL file when one exists and the shared SQL otherwise. Logical
version numbers stay aligned across backends.

### Fuel database

The fuel log has its own schema counter (currently v4) and its own migration
list. It uses the same framework, backup and refuse-newer rules. v3 rebuilt
`fillups` without the old CHF/EUR `CHECK`, preserving every row and index and
keeping `level_after`, `fx_chf_eur`, `total_chf` and `total_eur`; v4 makes
`fx_chf_eur`, `total_chf` and `total_eur` nullable so a fill-up with an
unavailable rate can be stored, preserving every row and value. PostgreSQL
drops the constraints in place. The fuel database is copied separately by
`dbcopy` and backed up as its own file/dump.

### Currencies, configuration and rates

Currency configuration is data, not environment: the main `settings` table
stores `currency_primary` and, optionally, `currency_secondary`. No settings
schema migration is needed. Missing keys keep the historical CHF + EUR default.
A NULL/empty secondary selects single-currency mode; the PUT validation rejects
a secondary equal to the primary, and existing stored data with equal values is
read as single-currency. `backend/app/currencies.py` owns the static 30-currency
catalog, validation and mode rules, so validation never depends on the network.

`fx_rates(date, chf_eur, source)` remains the historical CHF→EUR rate book:
`chf_eur` is EUR per 1 CHF. `fx_rates_ccy(date, base, quote, rate, source)`
caches every other pair with `rate` = quote units per 1 base unit. CHF/EUR
lookups keep using `fx_rates`, including the historical `DEFAULT_FX` fallback
(`source="default"`); that behaviour and its numbers are unchanged. A generic
request accepts a stored direct pair, its inverse or a stored cross through
CHF, then fetches the pair, then falls back to the nearest stored pair. If none
exists it returns no rate at all (`None`, source `unavailable`); a generic pair
never falls back to 1:1 or to `DEFAULT_FX`. A resolved generic lookup reports
`ecb`, `derived`, `nearest` or `identity`.

Every expense, income and fuel row stores its original `amount`/`currency` and
the canonical `amount_chf`/`amount_eur` (`total_chf`/`total_eur` for fuel),
computed with the rate of its own payment date. Those canonical rate and
amount columns (including `expenses.fx_chf_eur`) are nullable since main
v11/fuel v4: `NULL` means the rate for that row's date could not be resolved
(`amount_chf IS NULL`, or `total_chf IS NULL` for fuel, is the stored marker),
while the original amount and currency are always kept and every previously
stored conversion is preserved. `expenses.fx_chf_eur` is the canonical
EUR-per-CHF rate for that date; a non-CHF/EUR row's source-currency rate is
reflected in its canonical amounts. Display conversion returns the recorded
amount when source and target match, uses the stored canonical value for
CHF/EUR, and for any other configured target multiplies `amount_chf` by the
historical CHF→target rate for that row's date. If the stored canonical value
or the required rate is unavailable, the converted value is `null`; it is
never replaced by `0` or a 1:1 number.

`RateBook` memoises lookups per request and prefetches one date range per
needed currency, so list, statistics, import and report requests do not make
one network call per row. The unavailable result is cached too. Changing the
configuration only updates the two `settings` rows: it never updates
`expenses`, `income`, `fillups`, `daily_allocation`, `budgets`, `goals`,
`fx_rates` or `fx_rates_ccy`.

Legacy response fields such as `sum_chf`, `sum_eur`, `paid_in_chf` and
`paid_in_eur` remain for API compatibility; the frontend reads the configured
`*_display`/`*_alt` or `total`/`total_alt` fields. CSV exports keep the original
amount and currency; converted CHF/EUR columns are empty when the conversion is
unavailable (never `0.00` or a 1:1 value), and expense, income and fuel exports
end with an `FX Status` column (`ok`/`unavailable`) that imports accept and
ignore.

### Upgrade sequence

1. Read `schema_migrations` (and, on SQLite, `PRAGMA user_version`).
2. If the database is newer than the image knows, raise `SchemaTooNewError`
   before writing anything and refuse to serve traffic.
3. For an existing database, create a consistent online backup in
   `BACKUP_DIR`: `expenses-premigrate-v<N>-<UTC timestamp>.db` for SQLite, or
   `.dump` (`pg_dump --format=custom`) for PostgreSQL. Verify it (SQLite
   `PRAGMA integrity_check` + row counts; PostgreSQL `pg_restore --list`). A
   failed verification aborts the upgrade and removes the bad file.
4. Apply each pending migration in its own transaction, together with its
   `schema_migrations` row and the SQLite user-version update. On failure the
   transaction rolls back; the verified backup remains.
5. Seed categories and payment methods only on a fresh database.

Pre-migration backups are never pruned by the nightly retention. A legacy v1
SQLite database is recognized by its table/column shape and baselined without
re-running the historical schema files.

### `dbcopy` (SQLite → PostgreSQL)

`python -m app.dbcopy` is a one-way copy for a deliberate backend switch, not a
sync:

```bash
python -m app.dbcopy --from sqlite:////data/expenses.db --to "$DATABASE_URL" --force --verify
python -m app.dbcopy --from sqlite:////data/gas.db     --to "$FUEL_DATABASE_URL" --force --verify
```

- The source is migrated on a private snapshot first, so pending data
  migrations are never skipped.
- Every application table is copied in foreign-key order, including
  `audit_log`, `expenses.deleted_at`, `expense_id_seq` and `fx_rates_ccy`.
- `--verify` compares per-table counts and a deterministic content checksum
  (column-name order and row order independent).
- `--dry-run` reports without writing; `--force` replaces existing target rows.
  A forced copy clears, inserts and verifies in one transaction. PostgreSQL
  identity sequences are advanced only after verification succeeds, so a failed
  copy leaves both rows and sequences untouched.
- Ids, timestamps and offline `client_id` values are preserved exactly.

Operational instructions and rollback are in [`UPGRADE.md`](UPGRADE.md).

## 4. Data directory

Everything stateful is under `DATA_DIR` (default `/data`):

| Path | Contents |
|---|---|
| `expenses.db` | Main SQLite database (default) |
| `gas.db` | Fuel SQLite database |
| `secret.key` | Generated session-signing key when `SECRET_KEY` is unset (mode 0600) |
| `backups/` | Nightly and pre-migration backups; pre-migration files are never pruned |
| `exports/latest/` | `expenses.csv`, `income.csv`, `fuel.csv` |
| `exports/YYYY-MM-DD/` | Daily CSV snapshots, last `EXPORT_KEEP` kept |
| `reports/` | Monthly HTML reports |

With PostgreSQL the same directory holds the dumps and generated files; the
databases themselves live in PostgreSQL. The data volume is the unit to back
up: database files plus `secret.key`. Without `secret.key`, sessions are
invalidated on restart (a new key is generated), but data is unaffected.

## 5. API surface

All JSON endpoints live under `/api`. The API is split by concern:

| Router | Responsibility |
|---|---|
| `routes_data.py` | Expenses CRUD, trash/restore/history, bulk edit/delete, import/export, settings, countries, default payment method, saved expense views, FX preview/retry, backups |
| `routes_gas.py` | Fuel log CRUD, import/export, backup |
| `routes_misc.py` | Health, readiness, auth, metadata, reports, alerts |
| `routes_more.py` | Shops, statements, goals, checks, extra statistics |
| `routes_plan.py` | Budgets, fixed costs, income, forecast, plans |

`GET /api/openapi.json` is available for tooling; interactive docs pages are
disabled in production. The FastAPI route files are the authoritative endpoint
list; the README summarises the public ones.

`GET /api/stats/compare` (Q2) compares two inclusive periods through the same
`load_facts` / `keep` layer as `/api/stats/overview`. Bounds are required
(`a_start`, `a_end`, `b_start`, `b_end`) and accept `YYYY-MM` (whole month) or
`YYYY-MM-DD` (custom range); reversed ranges are rejected. The response carries
period day counts, KPIs, per-category A/B values, a cent-exact waterfall with an
explicit `rounding` residual, and drill-down parameters. Expense drill-downs use
`GET /api/expenses?basis=paid|spread&...`: `basis` switches the date filter to
payment date or allocation day, `category_id` matches the stats layer's
attributed category (non-hometown trip spending counts as Travel), and
`excl_travel` / `excl_rent` apply the same exclusions. In `spread` mode each row
also has `period_amount_chf` / `period_amount_eur` and the response has
`period_sum_chf` / `period_sum_eur`: those are the amounts that reconcile with
the comparison, while `sum_chf` / `sum_eur` remain full payment amounts.

Every request except `/api/auth/login`, `/api/auth/me`, `/api/health` and
`/api/ready` requires the session cookie when a password is configured. Any
non-GET request must also carry `X-App: 1`; this is a CSRF guard, not an
authentication mechanism.

### Currency configuration

Currency configuration is exposed through two settings endpoints and mirrored
in the metadata payload:

| Endpoint | Body / response |
|---|---|
| `GET /api/settings/currencies` | `{"primary", "secondary", "mode", "enabled", "supported"}`; `mode` is `dual` or `single`, `enabled` is the ordered configured pair (one code in single mode), and `supported` is the 30-entry `[{code, name}]` catalog |
| `PUT /api/settings/currencies` | `{"primary": "USD", "secondary": "GBP"}`; `secondary` is a required key and `null` (or `""`) selects single-currency mode. Both codes must be in the catalog and the secondary must differ from the primary. A rejected request returns 422 and leaves the stored settings untouched. |

`GET /api/meta` exposes the same block as `currencies` and chooses
`defaults.currency` from the most-used enabled currency among the 10 most recent
expenses, falling back to the primary. Display endpoints accept `ccy=<code>`
and default to the configured primary; an unknown or currently disabled code
returns 422. This
applies to the expense list, the stats endpoints, budgets, fixed costs, income,
goals, reports, alerts and the fuel log.

`secondary` is stored as NULL (not an empty string); a missing
`currency_secondary` row keeps the historical EUR default, while an explicitly
NULL row selects single-currency mode. This distinction is why deleting the
setting is not the same as choosing one currency.

### FX rates and unavailable conversions

`GET /api/fx` answers the currency preview; `date` is optional and defaults to
today. Without `base`/`quote` it returns the historical
`{"date", "chf_eur", "source"}` shape byte-for-byte unchanged. With both
parameters it returns the generic pair and an explicit availability flag:

```json
{"date": "2026-09-15", "base": "USD", "quote": "CHF", "rate": null,
 "source": "unavailable", "available": false}
```

A resolved pair returns `"available": true` with `rate` and its `source`
(`ecb`, `derived` or `nearest`; a stored direct pair keeps its stored source,
and CHF/EUR may report the historical `default`). A missing generic pair
returns HTTP 200 with `rate: null` and `source: "unavailable"`; it is never
turned into a 1:1 rate. The CHF/EUR pair keeps its `chf_eur` mirror and its
historical `DEFAULT_FX`/`source="default"` fallback.

`POST /api/fx/retry` re-fetches rates and repairs stored conversions. The body
is optional: `{"ids": [43, 44]}` limits the expense rows considered, while
income and fuel rows with NULL conversions are still retried. Without a body,
every expense, income and fuel row whose canonical amounts are NULL is
retried, and the allocations of repaired expenses are rebuilt. The response
is:

```json
{"expenses_resolved": 2, "income_resolved": 1, "fuel_resolved": 0,
 "still_unavailable": [{"kind": "expense", "id": 45, "name": "Hotel",
                        "currency": "VND", "date": "2026-09-15"}]}
```

Display-only missing rates (the row's own canonical value is known but the
display currency has no rate) need no stored repair: the next read resolves
the display rate again, using the network when enabled, and the UI's Retry
button calls this endpoint, reloads the view and reports what was resolved.

A write or CSV import never rejects or drops a row for a missing rate. The row
is stored with its original amount and currency; `amount_chf`/`amount_eur`
(fuel `total_chf`/`total_eur`) are NULL when unknown. The write response
carries `fx_unavailable: true`, and a CSV import adds a per-line warning
(`Line N (...): exchange rate unavailable for CUR on DATE; imported with
original amount, conversion pending`). A spread expense whose canonical value
is NULL still gets its allocation rows, with NULL `amount_chf`/`amount_eur`, so
it remains visible in spread views. On read surfaces, every converted field
`<f>` (`amount_display`, `amount_alt`, `period_amount_display`,
`period_amount_alt`, `value`, `typical`, `monthly`, `target_display`,
`saved_display`, budget `budget`/`spent`/`left`, …) follows one rule (a budget
row also reports `status: "unavailable"` when its limit cannot be converted;
`budget_total` follows the same rule):

- the value is `null` when it cannot be converted;
- `<f>_unavailable: true` accompanies the null;
- `fx_missing: {"base": ..., "quote": ..., "date": "YYYY-MM-DD"}` names the
  first missing rate (`base` = the row currency and `quote` = `"CHF"` for a
  missing canonical value; `base` = `"CHF"` and `quote` = the target for a
  missing display rate);
- `amount` and `currency` stay exactly as recorded.

A list row with no USD→CHF rate, viewed in CHF, therefore looks like:

```json
{"id": 43, "amount": 1000000, "currency": "USD",
 "amount_display": null, "amount_display_unavailable": true,
 "fx_missing": {"base": "USD", "quote": "CHF", "date": "2026-09-15"}}
```

Every response that aggregates converted values also carries:

```json
"fx_unavailable": {
  "count": 1,
  "rows": [{"kind": "expense", "id": 43, "name": "Hotel",
            "amount": 1000000, "currency": "VND", "date": "2026-09-15"}]
}
```

The `rows` entries use `kind` to identify the source (`expense`, `income`,
`fuel`, `budget` or `goal`), with the source amount and currency; `count` is
the number of affected rows.
`count: 0` (or an omitted block) means everything converted. Aggregates and charts exclude the listed rows; grouped trip rows
aggregate only their available children and are marked incomplete. The UI
marks the result incomplete (`N amount(s) not converted — exchange rate
unavailable`); the HTML report prints `–` for the affected values, adds the
note (`N amount(s) excluded — exchange rate unavailable`) and lists each
affected row with its date, name, original amount and currency. Neither plots
a fabricated value. CSV exports follow the rule described under
[Currencies, configuration and rates](#currencies-configuration-and-rates).

### Saved expense views

Named Expenses views are stored in the main `settings` table under the
`saved_expense_views` key as one validated JSON list; there is no schema
change. They are exposed through dedicated settings endpoints:

| Endpoint | Body / response |
|---|---|
| `GET /api/settings/saved-expense-views` | `{"views": [...]}` in the user's saved order |
| `PUT /api/settings/saved-expense-views` | `{"views": [...]}`; replaces the whole list atomically |

A view captures the concrete Expenses filter state, the search text, the sort
column/direction and the trip-grouping choice:

```json
{
  "views": [
    {
      "name": "Italy 2026",
      "filters": {
        "start": "2026-01-01",
        "end": "2026-12-31",
        "category_id": 3,
        "payment_method_id": null,
        "trip_id": null,
        "no_payment_method": false,
        "ids": [12, 18],
        "home_trip": false,
        "country": "IT"
      },
      "search": "groceries",
      "sort": "date",
      "dir": "desc",
      "group_trips": true
    }
  ]
}
```

Server-side limits: at most 20 views; names are 1–40 characters after
trimming and case-insensitively unique; `sort` is one of `date`, `name`,
`amount`, `category`, `payment_method`, `trip`, `created`; `dir` is `asc` or
`desc`; `group_trips` is boolean; string values are bounded. `start`/`end` are
concrete `YYYY-MM-DD` dates, not relative presets. Unknown fields (including
pagination/selection state) and malformed payloads are rejected with a 422
before anything is written, and a PUT never leaves a partial list. Filter ids
are not checked against categories/payment methods/trips at save time: stale
references are a client apply-time concern. For clients that mirror the
Expenses query string, the filter keys may also be sent as top-level fields
(not mixed with `filters`), and `q` is accepted as an alias for `search`. The
short endpoint alias `/api/settings/saved-views` is accepted for compatibility.

### Known trash, audit and import behaviour

These edge behaviours are intentional in the current release and are covered by
the audit/trash tests:

- **Restore does not re-apply trip rules.** Trip edits skip trashed rows, so a
  restored expense keeps the trip-derived `home_trip`/country values it had
  before it was trashed, even if its trip changed in the meantime. Edit the
  expense to apply the new values; the edit is audited.
- **Offline retry of a trashed `client_id` does not resurrect it.** The
  idempotent create returns HTTP 200 with the existing row, including its
  `deleted_at` marker, and leaves it in the trash. Clients must inspect
  `deleted_at`; a later `PUT` to a trashed id returns 404 until the row is
  restored.
- **`replace` import trashes before row validation.** A CSV with valid headers
  but invalid rows can move the previous live expenses to the trash before the
  row errors are reported. The rows are recoverable from **Recently deleted**;
  validating every row before trashing is a future improvement.

## 6. Front end

The front end is a Svelte 5 single-page app built by Vite into
`backend/static/` and served by FastAPI:

- Hash routing (`#/expenses`, `#/settings`, …) keeps deep links working behind
  any static file server and avoids server-side route configuration.
- Svelte 5 runes (`$state`, `$derived`, …) hold page state; a small shared
  store in `src/lib/state.svelte.js` keeps the currency configuration, the
  selected display currency (reconciled to the primary when a saved choice is
  no longer enabled), period and the current month in sync across pages.
- Converted fields can be `null` when a rate is unavailable. `inCcy` keeps the
  null instead of falling back to a legacy canonical field, surfaces render
  `–` with a per-row "Rate unavailable" marker and the response banner, and
  charts skip unavailable values rather than plotting them as zero. Retry
  calls `POST /api/fx/retry` and reloads the current view.
- ECharts is loaded lazily so the first screen does not pay for the charting
  library.
- The PWA shell (`manifest.webmanifest`, service worker) caches the app for
  offline use. Quick-add entries made offline go into an IndexedDB queue and
  carry a `client_id`; the server uses it as an idempotency key so replaying a
  queued request after a reconnect cannot create duplicates. The same
  `client_id` survives delete/restore and appears in the history snapshot.
- There is no separate front-end server in production: the container serves
  `index.html` for any non-API path. `npm run dev` proxies `/api` to the
  backend for local development.

## 7. Background jobs

One daemon thread per process (`backend/app/tasks.py`) performs:

- a consistent backup of both databases at `BACKUP_HOUR`, with retention
  `BACKUP_KEEP` (pre-migration/pre-restore copies excluded from pruning);
- the CSV export after the backup, with `EXPORT_KEEP` daily folders;
- the monthly report on day 1 of the month (saved, optionally e-mailed);
- an FX refresh from the configured provider every six hours. This refreshes
  the canonical CHF/EUR series into `fx_rates`; other configured pairs are
  fetched on first use and cached in `fx_rates_ccy`.

Set `BACKGROUND_TASKS=0` for tests and smoke runs. The jobs are best-effort: a
failure is logged and does not stop the web server or the other jobs. With
multiple app replicas each replica would run its own jobs; the supported
deployment is one app process, and the single-process limitation is documented
in [`DEPLOYMENT.md`](DEPLOYMENT.md).

## 8. Security model

The full proxy and header contract is in [`DEPLOYMENT.md`](DEPLOYMENT.md). In
short:

- Login is optional. With `APP_PASSWORD` or `APP_PASSWORD_HASH` set, a signed,
  HttpOnly, SameSite=Lax session cookie is issued; `Secure` is set when the
  request arrived over HTTPS. Without either variable the app intentionally
  runs open and logs a warning — only for a trusted LAN or VPN.
- The session token is signed with `SECRET_KEY` (or a generated
  `data/secret.key`). Passwords are PBKDF2-SHA256; the hash format avoids `$`
  so it is safe in `.env` files.
- Login throttling is per client IP, in memory, bounded to 4096 tracked
  addresses. It is a single-process protection; put a proxy rate limit in
  front if you scale out.
- Every response carries CSP, `X-Frame-Options: DENY`, `nosniff`,
  `Referrer-Policy: no-referrer` and a deny-all `Permissions-Policy`. HSTS is
  sent only when the request arrived over HTTPS.
- The proxy must overwrite `X-Forwarded-For`; Uvicorn trusts the first hop.
  This affects throttling and secure-cookie detection. The exact nginx setting
  and the warning are in `DEPLOYMENT.md`.
- Database credentials belong in the environment or a mounted secret file,
  never in the repository. URLs are redacted from logs and health output.

## 9. Calculation rules

These are the rules the product must preserve. They come from the original
legacy spreadsheet; the regression suite checks a reference period against it
to the cent, and the values themselves are not repeated here.

| | Rule |
|---|---|
| Currency configuration | The primary and optional secondary live in `settings`; a missing `currency_secondary` key keeps the CHF + EUR default, while an explicitly empty/NULL secondary means single-currency mode. Changing them never rewrites recorded rows or historical rates. |
| FX | Canonical rate = EUR per 1 CHF on the payment date. CHF rows: EUR = amount × rate. EUR rows: CHF = amount ÷ rate. Other currencies store their payment-date CHF value and derive both canonical amounts when a rate is available. Displaying a total in a configured currency uses each row's historical rate, never today's. A missing generic rate stores NULL canonical amounts, displays and aggregates as unavailable, and is excluded from converted totals; it never becomes 1:1. The CHF/EUR path and `DEFAULT_FX` fallback are unchanged. |
| Spread | Start = *Covers from* (or the payment date). Each of the *Days* days gets amount ÷ days. Same rule as the legacy spreadsheet's amortized tables. |
| Essential | A flag on each category. Imported as Rent, Bills & Utilities, Car, Parking, Groceries, Transportation. |
| Travel / Rent | "Travel" = the Travel category (flights, hotels, trains…) plus anything else spent on a trip (e.g. a restaurant on holiday tagged Food), except on hometown visits. Used by "Without travel" in the summaries, the "Travel & trips" switch and the month projection (counted once, not extrapolated). Rent-type categories are left out of Top shops and the Pareto chart. Enter what you bought (a holiday dinner is Food + the trip): the expense and the Trips tab keep Food, while the Dashboard and This month charts show it under Travel. |
| Compare (Q2) | Two periods are aggregated independently with the same Paid/Spread facts, currency and exclusions as the Dashboard. Payments = distinct expenses contributing to the period (payment-date rows for Paid; distinct expenses with an allocation in range for Spread). Average ticket = total ÷ payments (on Spread this is an allocated amount, not the original payment). Waterfall: A total + per-category deltas + the explicit `rounding` residual = B total, in integer cents. Per-day = period total ÷ inclusive calendar days; empty periods return 0, never a division by zero. |
| Dashboard summary | The legacy spreadsheet's key figures for the chosen period: total spent (all, essential, non-essential, without travel) and the average per month over the complete months. Every expense counts, whatever the excl. Travel / excl. Rent switches. |
| Cashback | Rate per payment method (Settings › Payment methods, e.g. 1 = 1%). Cashback = rate × what you paid with it, by payment date (also negative for refunds). Shown on the Dashboard summary, the Payment methods page, the Home screen and the monthly report; it is not subtracted from your spending totals. |
| Projected month end | (spent − everyday) + everyday ÷ today's day × days in month. *Everyday* = excluding Travel and Rent. |
| Payment methods | One column per payment method used in the period: cards, bank accounts, cash (1 to 1, no mapping). Payment dates, like *Spese Carte*. "Statement check" (Settings) only decides which ones appear in the statement check. |
| Trips in lists | The expense list, "Latest" and the Dashboard's top shops / biggest expenses show a trip as one line with its total (✈). Click it to see its expenses; untick "One line per trip" on the Expenses page to see every expense. |
| Trips summary | Trips tab, for holidays, hometown visits or all: number of trips, total, average per trip and per day (days = trip dates, or the days its expenses cover). The split by category (per trip, per day, share) only uses trips entered expense by expense, i.e. with something besides a Travel-category line, so trips saved as one Travel amount don't make hotels or food look cheaper. Enter a holiday as Hotel / Transportation / Food… with the trip ticked. |
| Currency switch | In two-currency mode every total and chart switches between the configured pair using the amounts computed at each row's own payment date. Rows whose conversion is unavailable show as unavailable and are excluded from both totals. In single-currency mode the alternative amount equals the display amount and the switch/dual columns are hidden. |
| Budgets | Compared with the month's spending in the current Paid/Spread view. "Heading over" uses the month-end projection. A budget set in another configured currency is converted at the latest known rate; if that rate is unavailable, the converted budget/spent/left values are unavailable and flagged instead of being fabricated. |
| Fixed costs | Per shop over the last 2 years: a regular gap (monthly, every 2 months, quarterly, half-yearly, yearly), most gaps close to it, amounts within ±35%, and still active. Per month = usual amount × 30.44 ÷ gap in days. Your "fixed / not fixed" choices always win. |
| Statement check | Statement for month M with billing day *d* covers day *d* of M−1 to day *d*−1 of M (billing day 1 = calendar month). Shown as OK if within 1% (min. 1 in the card's currency). |
| Savings rate | (income − spending) ÷ income, per month, with spending in the current Paid/Spread view. |
| Country | Saved per expense. When importing a file without a Country column: hometown trip → IT, CHF → CH, EUR → FR, trips left empty (fix any with bulk edit). |
| Forecast | Per month: fixed costs on their expected dates (from the fixed-cost detection) + your average everyday spending of the last 6 complete months (without fixed costs, travel and rent) + costs already recorded for those days (e.g. a flight paid earlier, spread over the trip). Saving = your average income of the last 3 months − that. |
| Alerts | A regular payment whose last amount differs by more than 3% (min. 1) from the previous one; a regular payment more than 10 days late; an expense in the last 45 days above 4× its category's median (and 80+); budgets over or heading over. Dismissed alerts don't come back (Settings › App to reset). |
| Savings goals | Saved = the amounts you add to the goal. Pace = what you added in the last 3 months ÷ 3; the expected date follows from it. |
| Fuel | Per stretch between two fill-ups, measured at the fill-up that ends it (its litres refill what you burned). km = odometer at the end − at the start; litres = litres put in at the end (+ partial fills of unknown level in between) + (tank level after the start − after the end) × tank size. Full tanks at both ends: the tank size doesn't matter. Not filled to the top: pick ¾ / ½ / ¼ and the stretch is estimated (≈) with the tank size (Fuel page, default 40 l). l/100 km = 100 × litres ÷ km, km/l = km ÷ litres, cost per km = cost of those litres ÷ km. Overall figures add up all stretches. |
| Weekend | Saturday and Sunday. |
| First half | Days 1–15. |

### Where the app intentionally differs from the legacy spreadsheet

These are corrections, not regressions:

- **Weekend** in the spreadsheet is `WEEKDAY(E2) > 5`. With Sunday = 1, that
  counts **Friday + Saturday**, not Saturday + Sunday.
- **First Half** in the spreadsheet looks at the *next* row (`DAY(E3)`) and uses
  `< 15`.
- **Day-first dates**: a date written `01/07/2026` is read as **7 January** by
  the spreadsheet; the importer reads day-first dates as DD/MM and puts it on
  1 July.
- **Without travel** in the spreadsheet leaves out the Travel category only;
  the app also leaves out other spending tagged with a (non-hometown) trip.

Any future intentional change to a rule above must be called out in
`CHANGELOG.md` under `Changed`, with the reason and the migration/backfill (if
any).

## 10. Testing map

The test layout mirrors the architecture:

| Layer | Location | What it proves |
|---|---|---|
| Calculation and allocation logic | `backend/tests/test_logic.py`, `test_insights.py`, `test_plan.py` | Paid/spread maths, FX, trips, projections, fixed costs, budgets, goals |
| API behaviour | `test_api.py`, `test_gas.py`, `test_audit_trash.py`, `test_default_payment_method.py`, `test_country_catalog.py`, `test_saved_views.py`, `test_currencies.py`, `test_currency_surfaces.py`, `test_fx_unavailable.py`, `test_fx_read_surfaces.py` | CRUD, validation, soft delete/restore/history, settings endpoints, currency configuration, generic display surfaces and unavailable-rate handling |
| DB abstraction | `test_db_abstraction.py`, `test_postgres_backend.py` | Row/parameter/transaction parity on SQLite and PostgreSQL |
| Migrations and upgrades | `test_migrations_framework.py`, `test_upgrade_matrix.py`, `test_review_adversarial.py`, `test_currencies.py`, `test_fx_unavailable.py` | v8→v11 and fuel v2→v4 with realistic data, transactional failure, backup verification, refuse-newer, dbcopy fidelity |
| Readiness and security | `test_readiness.py`, `test_security.py` | 503 reasons, headers/CSP, HSTS, login throttling, CSRF guard |
| Front-end units | `frontend/src/**/*.test.js` | State and component behaviour with Vitest + Testing Library, including currency state, toggle, forms, lists, settings and unavailable conversion states |
| Browser smoke | `frontend/e2e/smoke.spec.js`, `frontend/e2e/fx-unavailable.spec.js` | Real built app: login-less shell, add, edit, list, countries, default payment method, axe accessibility, delete→undo, trash restore, missing-rate warning/retry |
| Packaging | `.github/workflows/ci.yml`, `scripts/ci/*` | SQLite and PostgreSQL suites, compose smoke, multi-arch build/smoke, gitleaks |

CI runs the same check, unit, build, Playwright, backend-test and compose commands
a contributor runs locally; [`CONTRIBUTING.md`](../CONTRIBUTING.md) lists them.
Database and migration changes are expected to come with a test that fails on
the old schema and passes on the new one, on both backends.
