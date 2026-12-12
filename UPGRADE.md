# Upgrade notes

## December 2026 — schema v11/v4: unavailable FX rates

This release upgrades the **expenses** database from logical schema v10 to
**v11** and the **fuel** database from v3 to **v4**. The migration only makes
the canonical conversion columns nullable; it does not convert, rewrite or
delete any amount.

### What changes

- Main v11 makes `expenses.fx_chf_eur`/`amount_chf`/`amount_eur`,
  `income.fx_chf_eur`/`amount_chf`/`amount_eur` and
  `daily_allocation.amount_chf`/`amount_eur` nullable. Fuel v4 makes
  `fillups.fx_chf_eur`/`total_chf`/`total_eur` nullable.
- `NULL` is the stored marker for "exchange rate unavailable". The original
  `amount`/`currency` (`total_price`/`currency` for fuel) are always kept, and
  every previously non-NULL canonical value is preserved exactly. No row is
  rejected, dropped or rewritten by the upgrade.
- Existing CHF/EUR rows and the historical CHF/EUR rate path are unchanged.
  Generic pairs with no stored, nearest or fetchable rate are shown as
  unavailable instead of 1:1; new writes and imports keep the row with NULL
  canonical values. `POST /api/fx/retry` repairs those NULL conversions once a
  rate is available, including after the upgrade.
- SQLite rebuilds the affected tables with their rows, indexes and foreign
  keys; PostgreSQL drops the NOT NULL constraints in place. `dbcopy` includes
  the nullable columns; the target must already be at v11/v4.

### Upgrade and rollback

The upgrade is automatic, transactional and forward-only. Before a non-fresh
database is changed, the app writes and verifies a `*-premigrate-v10-*` (main) /
`*-premigrate-v3-*` (fuel) backup, named for the schema version the database had
before the migration. Keep it until the new version has been checked.

- **SQLite:** start the new version and check an existing expense, an income
  row, a spread allocation and the fuel log. To roll back, stop the app, restore
  the `*-premigrate-v10-*.db` / `*-premigrate-v3-*.db` files, remove matching
  `-wal`/`-shm` files, and start the previous image.
- **PostgreSQL:** the v11/v4 migrations alter the columns in place, so rows,
  indexes and identity columns are untouched. Restore the verified
  pre-migration `.dump` with `pg_restore` before starting the previous image;
  see `docs/UPGRADE.md` §5.
- A database already at v11/v4 is refused by an older image ("database written
  by a newer version"); restore the matching pre-migration backup first.
- No new environment variable is required. `FX_ENABLED=0` still makes no
  network calls; missing generic rates are now shown as unavailable instead of
  falling back to 1:1. `DEFAULT_FX` remains only the CHF/EUR last resort.

## December 2026 — schema v10/v3: configurable currencies

This release upgrades the **expenses** database from logical schema v9 to
**v10** and the **fuel** database from v2 to **v3**. The migration makes the
currency column generic; it does not convert or rewrite any amount.

### What changes

- `expenses`, `income`, `budgets` and `goals` (main v10) and `fillups` (fuel v3)
  are rebuilt or altered without `CHECK (currency IN ('CHF','EUR'))`. Every row,
  column, index and canonical CHF/EUR value is preserved.
- Main v10 adds `fx_rates_ccy(date, base, quote, rate, source)`, a per-date
  cache for every supported pair. The historical `fx_rates` CHF/EUR table is
  untouched.
- Currency selection is stored in the existing `settings` table
  (`currency_primary`, optional `currency_secondary`); no data migration is
  needed. An existing install keeps **CHF + EUR** until you change it in
  **Settings › Currencies**.
- Changing the pair later never rewrites expenses, fuel, allocations, budgets,
  goals or historical rates. The app only offers and displays the configured
  currencies; canonical `amount_chf` / `amount_eur` values stay as recorded.
- The fuel log follows the same configuration. No app surface remains
  CHF-only; the canonical columns and the legacy CHF/EUR rate table are data
  compatibility, not a screen restriction.

### Upgrade and rollback

The upgrade is automatic, transactional and forward-only. Before a non-fresh
database is changed, the app writes and verifies a `*-premigrate-v9-*` (main) /
`*-premigrate-v2-*` (fuel) backup, named for the schema version the database had
before the migration. Keep it until the new version has been checked.

- **SQLite:** start the new version and check Settings › Currencies, an existing
  expense in each recorded currency, and the fuel log. To roll back, stop the
  app, restore the `*-premigrate-v9-*.db` / `*-premigrate-v2-*.db` files, remove
  matching `-wal`/`-shm` files, and start the previous image.
- **PostgreSQL:** the v10/v3 migrations drop the old constraints in place, so
  rows, indexes and identity columns are untouched. Restore the verified
  pre-migration `.dump` with `pg_restore` before starting the previous image;
  see `docs/UPGRADE.md` §5.
- A database already at v10/v3 is refused by an older image ("database written
  by a newer version"); restore the matching pre-migration backup first.
- `dbcopy` includes `fx_rates_ccy` in the copy and in the `--verify` checks; the
  target must already be at v10/v3.
- No new environment variable is required. `FX_ENABLED` and `DEFAULT_FX` keep
  their existing meaning; currencies are chosen in the app.

## December 2026 — schema v9: expense trash and audit history

This release upgrades the **expenses** database from logical schema v8 to **v9**.
The fuel database is unchanged.

### What changes

- `expenses.deleted_at` is added. `DELETE /api/expenses/{id}` now moves a row to
  **Recently deleted** instead of destroying it.
- A new `audit_log` table records `create`, `update`, `delete` and `restore`
  actions with complete old/new JSON snapshots. It starts empty at the upgrade:
  history is recorded from v9 onward, since older edits cannot be reconstructed.
  Permanent deletion is recorded as a final `delete` entry with an empty new
  snapshot, so the history remains available after the expense row itself is
  gone. An `expense_id_seq`
  high-water table prevents SQLite from reusing a permanently deleted id, so a
  new expense can never inherit the old expense's history.
- Normal expense reads, search, suggestions, statistics, fixed-cost detection,
  checks, reports and CSV exports exclude trashed rows. Existing totals do not
  change when the migration runs.
- Offline `client_id` values and all original expense fields survive
  delete/restore.
- CSV imports write `create` entries; an import in `replace` mode moves the
  previous live rows to the trash (with `delete` entries) rather than
  destroying them.

### API

- `GET /api/expenses/trash` — list trashed expenses.
- `POST /api/expenses/{id}/restore` — restore one expense.
- `POST /api/expenses/bulk-restore` — restore `{ "ids": [...] }`.
- `DELETE /api/expenses/{id}/permanent` — permanently delete one trashed expense.
- `POST /api/expenses/trash/empty` (also `DELETE /api/expenses/trash` or
  `DELETE /api/expenses/trash/empty`) — empty the trash.
- `GET /api/expenses/{id}/history` — audit entries and the current expense snapshot.

### Upgrade and rollback

The upgrade is automatic, transactional and forward-only. Before a non-fresh
database is changed, the app writes and verifies a `*-premigrate-v8-*` backup in
`data/backups/` (a SQLite file or PostgreSQL custom-format dump). Keep that file
until the new version has been checked.

- **SQLite:** start the new version, then verify Settings → Checks, the expense
  list and Recently deleted. To roll back, stop the app, restore the
  `*-premigrate-v8-*.db` file over `data/expenses.db`, remove any matching
  `-wal`/`-shm` files, and start the previous application version.
- **PostgreSQL:** the matching logical v9 migration creates the same column and
  table using a native identity column. The verified pre-migration backup is a
  `*-premigrate-v8-*.dump`; restore it with `pg_restore` into an empty database
  before starting the previous application version.
- **SQLite → PostgreSQL `dbcopy`:** migrate the source first. The target must be
  at schema v9; `audit_log` and `expenses.deleted_at` are included in the copy
  and in `--verify` count/content checks.

## Earlier upgrades

Each previous schema release used the same versioned migration framework. The
migration history is recorded in `schema_migrations` (and SQLite's
`PRAGMA user_version`); a database written by a newer app version is refused
rather than downgraded.