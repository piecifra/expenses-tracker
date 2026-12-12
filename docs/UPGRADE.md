# Upgrade, backup and rollback

This is the operator guide for keeping an Expenses installation healthy across
releases. It covers the one-command upgrade, the backups the app makes, restore
and rollback for both database backends, the SQLite → PostgreSQL copy, and the
failure modes you are likely to meet.

An upgrade never deletes a volume. **Do not run `docker compose down -v`** as
part of an upgrade or rollback — `-v` deletes the database volume.

## 1. Version compatibility policy

- Releases follow Semantic Versioning; the database schema has its own logical
  version (main **v11**, fuel **v4** in this release).
- An image upgrades an older database automatically. It applies one migration
  per transaction and records each version in `schema_migrations`.
- An image **never downgrades** a database. If the database is newer than the
  image knows, startup fails with a "database written by a newer version"
  error and `/api/ready` stays 503. Upgrade the image instead.
- To go back to an older image after a migration, restore the verified
  pre-migration backup that matches that image (sections 4 and 5).
- The fuel database has its own version counter. An expense-only release may
  leave the fuel schema unchanged; both are checked before the app serves
  traffic.
- Pre-migration backups are forward-compatible evidence: keep them even after a
  successful upgrade, at least until you have checked the new version.

## 2. One-command upgrade

### From a published image

```bash
docker compose -f "$COMPOSE_FILE" pull
docker compose -f "$COMPOSE_FILE" up -d
```

### From source (the NAS/Container Manager path)

```bash
git pull --ff-only
docker compose -f "$COMPOSE_FILE" up -d --build
```

`--build` rebuilds the app image; `up -d` recreates only what changed. Never
copy a new image over a running container by hand.

Set the compose file once per shell:

```bash
# SQLite stack
COMPOSE_FILE=docker-compose.yml

# PostgreSQL stack
COMPOSE_FILE=docker-compose.postgres.yml
```

Before the first upgrade from an older checkout, check the data mount. The
compose files default to the named volume `expenses-data`. If the existing
deployment used a bind mount (`./data:/data`), add `DATA_VOLUME=./data` to
`.env` **before** `up`. Without it, Compose starts a new empty named volume while
the old database still sits unused in `./data`.

The app creates and verifies a pre-migration backup before touching the schema.
A failed migration leaves the old database intact and the container refuses to
serve traffic with a clear error.

### Verify

```bash
docker compose -f "$COMPOSE_FILE" ps
docker compose -f "$COMPOSE_FILE" logs --tail=100 expenses
curl -fsS "http://127.0.0.1:${PORT:-8090}/api/health"   # liveness + version
curl -fsS "http://127.0.0.1:${PORT:-8090}/api/ready"    # DB reachable + migrated
```

`/api/ready` returning 503 means the container is not ready: read the logs and
do not send traffic to it. The Docker health check uses the same endpoint.

### Unavailable FX rates (main v11, fuel v4)

This release upgrades the main database from logical v10 to **v11** and the
fuel database from v3 to **v4**. It makes the canonical conversion columns
nullable; it does not convert, rewrite or drop any amount.

- **Main v11:** `expenses.fx_chf_eur`/`amount_chf`/`amount_eur`,
  `income.fx_chf_eur`/`amount_chf`/`amount_eur` and
  `daily_allocation.amount_chf`/`amount_eur` become nullable. `NULL` means the
  payment-date rate was unavailable; the original amount and currency are
  preserved, as is every existing non-NULL canonical value.
- **Fuel v4:** `fillups.fx_chf_eur`/`total_chf`/`total_eur` become nullable for
  the same reason; the original total price and currency are preserved.
- **Rows are preserved:** the migration makes no data change. SQLite rebuilds
  the affected tables with their rows, indexes and foreign keys; PostgreSQL
  drops the NOT NULL constraints in place. An upgrade never rejects or drops a
  row.
- **Repair:** rows stored with NULL conversions can be filled later with
  `POST /api/fx/retry` once a rate is available; the original amount and
  currency stay in place until then.
- **Upgrade:** automatic and transactional on the first start. The verified
  pre-migration backup is named for the schema version the database had before
  the migration: `expenses-premigrate-v10-*` for main, `gas-premigrate-v3-*`
  for fuel. After the upgrade, check an existing expense, an income row, a
  spread allocation and a fuel entry.
- **Rollback:** stop the app, restore the `*-premigrate-v10-*` /
  `*-premigrate-v3-*` files as in sections 4 and 5, and start the previous
  image. An older image refuses a v11/v4 database ("database written by a newer
  version"), so restore the matching backup first.
- **PostgreSQL:** the v11/v4 migrations alter the columns in place; rows,
  indexes and identity columns are not rebuilt. The verified pre-migration
  `.dump` is restored with `pg_restore` as in section 5.
- **SQLite → PostgreSQL `dbcopy`:** migrate the source first, then copy into a
  target already at v11/v4. The nullable canonical columns are included.

No new environment variable is required. `FX_ENABLED=0` still means no network
calls; a generic pair with no stored or nearest rate is reported as unavailable
(never 1:1), and `DEFAULT_FX` remains only the CHF/EUR last resort.

### Configurable currencies (main v10, fuel v3)

This release upgrades the main database from logical v9 to **v10** and the fuel
database from v2 to **v3**. It makes the currency column generic; it does not
convert or rewrite any amount.

- **Main v10:** rebuilds `expenses`, `income`, `budgets` and `goals` without
  `CHECK (currency IN ('CHF','EUR'))`. On SQLite the rows, columns and indexes
  are preserved; `daily_allocation` and `goal_contributions` are copied aside
  and restored while the parent tables are rebuilt. PostgreSQL drops the four
  constraints in place. The migration also adds `fx_rates_ccy`; the historical
  `fx_rates` table is untouched.
- **Fuel v3:** rebuilds `fillups` without the same CHF/EUR check, preserving
  every row and index plus `level_after`, `fx_chf_eur`, `total_chf` and
  `total_eur`. PostgreSQL drops the constraint in place.
- **No data rewrite:** `currency`, `fx_chf_eur`, `amount_chf`, `amount_eur`,
  `total_chf` and `total_eur` stay exactly as recorded. Currency selection is
  stored in the main `settings` table (`currency_primary` and optional
  `currency_secondary`); an existing install keeps CHF + EUR until you change it
  in **Settings › Currencies**.
- **Upgrade:** automatic and transactional on the first start. The verified
  pre-migration backup is named for the schema version the database had before
  the migration: `expenses-premigrate-v9-*` for main, `gas-premigrate-v2-*` for
  fuel. After the upgrade, check Settings › Currencies, one existing expense in
  each recorded currency, and the fuel log.
- **Rollback:** stop the app, restore the `*-premigrate-v9-*` /
  `*-premigrate-v2-*` files as in sections 4 and 5, and start the previous
  image. An older image refuses a v10/v3 database ("database written by a newer
  version"), so restore the matching backup first.
- **PostgreSQL:** the v10/v3 migrations drop the old constraints in place; rows,
  indexes and identity columns are not rebuilt. The verified pre-migration
  `.dump` is restored with `pg_restore` as in section 5.
- **SQLite → PostgreSQL `dbcopy`:** migrate the source first, then copy into a
  target already at v10/v3. `fx_rates_ccy` is included in the copy and in the
  `--verify` checks.

No new environment variable is required. `FX_ENABLED` and `DEFAULT_FX` keep
their existing meaning; currencies are chosen in the app, not in `.env`.

## 3. Where backups live

All backups are under `BACKUP_DIR` (default `/data/backups`):

- SQLite pre-migration: `expenses-premigrate-v<N>-<UTC timestamp>.db` and
  `gas-premigrate-v<N>-<UTC timestamp>.db`.
- PostgreSQL pre-migration: `expenses-premigrate-v<N>-<UTC timestamp>.dump` and
  `gas-premigrate-v<N>-<UTC timestamp>.dump` (`pg_dump --format=custom`).
- `<N>` is the version the database had **before** the migration. Coming from
  the previous v10/v3 release, main backups are `v10` and fuel backups are
  `v3`.
- Nightly rolling backups: `expenses-YYYY-MM-DD_HHMM.db`, `gas-….db` for
  SQLite; PostgreSQL uses the same `pg_dump` naming under `BACKUP_DIR`.
- Pre-migration backups are **never** deleted by `BACKUP_KEEP` pruning.

Accessing the files:

- If `DATA_VOLUME=./data` (recommended on a NAS), they are in
  `./data/backups/` on the host. Include that folder in Hyper Backup or another
  off-site copy.
- With the default named volume, copy them out with
  `docker compose -f "$COMPOSE_FILE" cp expenses:/data/backups ./backups-$(date -u +%Y%m%dT%H%M%SZ)`
  or use **Settings › Import & backup › Download database backup**.

The app verifies a backup before migrating:

- SQLite: `PRAGMA integrity_check` plus row counts from the source.
- PostgreSQL: `pg_restore --list` must list the archive's schema objects.

A backup that cannot be verified aborts the upgrade and the bad file is
removed. A failed `pg_dump` (for example because `pg_dump` cannot connect or the
server is newer than the client) also aborts: the app refuses to migrate without
a verified backup.

## 4. Restore SQLite

Stop the app first so no WAL is written during the copy.

```bash
docker compose -f docker-compose.yml stop expenses

# Pick the newest verified pre-migration backup:
docker compose -f docker-compose.yml run --rm --no-deps expenses ls -lt /data/backups

# Replace the live DB and drop stale WAL/SHM files. Use the exact filename:
docker compose -f docker-compose.yml run --rm --no-deps --entrypoint sh expenses -c \
  'cp /data/backups/expenses-premigrate-v10-20260101_030000123456.db /data/expenses.db &&
   rm -f /data/expenses.db-wal /data/expenses.db-shm'

# Fuel database, if it was migrated too:
docker compose -f docker-compose.yml run --rm --no-deps --entrypoint sh expenses -c \
  'cp /data/backups/gas-premigrate-v3-20260101_030000123456.db /data/gas.db &&
   rm -f /data/gas.db-wal /data/gas.db-shm'

docker compose -f docker-compose.yml start expenses
```

Verify:

```bash
docker compose -f docker-compose.yml exec -T expenses \
  python -c "import sqlite3; c=sqlite3.connect('/data/expenses.db'); print(c.execute('PRAGMA integrity_check').fetchone()[0])"
docker compose -f docker-compose.yml exec -T expenses \
  python -c "import sqlite3; c=sqlite3.connect('/data/gas.db'); print(c.execute('PRAGMA integrity_check').fetchone()[0])"
curl -fsS "http://127.0.0.1:${PORT:-8090}/api/ready"
```

If `DATA_VOLUME=./data`, an equivalent offline restore is: stop the app, copy
the backup over `./data/expenses.db`, delete `expenses.db-wal`/`-shm`, and start
the app.

A manual backup before an upgrade (even when no migration is expected):

```bash
docker compose -f docker-compose.yml exec -T expenses python -m app.migrate backup
# or: Settings › Import & backup › Download database backup
```

## 5. Restore PostgreSQL

Stop the app; keep PostgreSQL running. `pg_restore` connects to the existing
database and recreates the schema from the custom-format dump.

```bash
docker compose -f docker-compose.postgres.yml stop expenses

# Stream the dump from the app volume; no host path needed:
docker compose -f docker-compose.postgres.yml run --rm --no-deps -T expenses \
  cat /data/backups/expenses-premigrate-v10-20260101_030000123456.dump \
  | docker compose -f docker-compose.postgres.yml exec -T db \
      pg_restore --clean --if-exists --no-owner --no-acl \
      -U "${POSTGRES_USER:-expenses}" -d "${POSTGRES_DB:-expenses}"

# Fuel database:
docker compose -f docker-compose.postgres.yml run --rm --no-deps -T expenses \
  cat /data/backups/gas-premigrate-v3-20260101_030000123456.dump \
  | docker compose -f docker-compose.postgres.yml exec -T db \
      pg_restore --clean --if-exists --no-owner --no-acl \
      -U "${POSTGRES_USER:-expenses}" -d "${POSTGRES_FUEL_DB:-expenses_fuel}"

docker compose -f docker-compose.postgres.yml start expenses
```

Verify the archive before restoring (optional but recommended):

```bash
docker compose -f docker-compose.postgres.yml run --rm --no-deps -T expenses \
  pg_restore --list /data/backups/expenses-premigrate-v10-20260101_030000123456.dump | head
```

Then check `/api/ready`, the expense list and the fuel log. If the app refuses
to start after a rollback, the database is newer than the image: restore the
pre-migration dump that matches the older image, then start it.

For a manual PostgreSQL backup outside the app (both databases):

```bash
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
docker compose -f docker-compose.postgres.yml exec -T db \
  pg_dump --format=custom --no-owner --no-acl \
  -U "${POSTGRES_USER:-expenses}" "${POSTGRES_DB:-expenses}" \
  > "data/backups/expenses-manual-$STAMP.dump"
docker compose -f docker-compose.postgres.yml exec -T db \
  pg_dump --format=custom --no-owner --no-acl \
  -U "${POSTGRES_USER:-expenses}" "${POSTGRES_FUEL_DB:-expenses_fuel}" \
  > "data/backups/gas-manual-$STAMP.dump"
```

With a named data volume, write the dump inside the app volume instead:

```bash
docker compose -f docker-compose.postgres.yml exec -T db \
  pg_dump --format=custom --no-owner --no-acl \
  -U "${POSTGRES_USER:-expenses}" "${POSTGRES_DB:-expenses}" \
  | docker compose -f docker-compose.postgres.yml exec -T expenses \
      sh -c 'cat > /data/backups/expenses-manual-'"$STAMP"'.dump'
```

## 6. Roll back the application image

Use the previous release tag; do not rebuild from an arbitrary old checkout
unless you are deliberately testing source.

```bash
# .env or the shell:
IMAGE_NAME=ghcr.io/OWNER/expenses:1.9.0
docker compose -f "$COMPOSE_FILE" pull
docker compose -f "$COMPOSE_FILE" up -d
```

If the failed release already ran a migration, the older app will correctly
refuse a database written by a newer schema. In that case:

1. Stop the app.
2. Restore the pre-migration backup for the version you are returning to
   (sections 4/5).
3. Start the older image with the same `IMAGE_NAME`.
4. Confirm `/api/ready` and spot-check data.

Do not use `down -v`, and do not delete the failed release's backup: it is the
evidence needed to diagnose the migration.

## 7. Refuse-newer and failed-migration behaviour

- If `schema_migrations` (or SQLite `user_version`) is newer than the image
  knows, startup fails with a "database written by a newer version" message and
  the container stays unhealthy. Upgrade the image instead of downgrading the
  database.
- If a migration fails, its transaction is rolled back, the verified backup
  stays in `BACKUP_DIR`, the container refuses to serve traffic and the logs
  name the failing version. Capture the logs before restoring.
- The nightly prune never touches `*premigrate*` or `*prerestore*` files.
- A failed backup verification aborts the migration before any schema change.

## 8. Moving SQLite → PostgreSQL with `dbcopy`

`dbcopy` is a one-way copy for a deliberate backend switch, not a live sync.
Stop writes to the source (stop the app) before the final copy.

1. Create an empty PostgreSQL database (or use the compose service with an
   empty `POSTGRES_DB`) and start the app once against it so the target schema
   is at the current version. The tool refuses a target that is not migrated.
   A freshly migrated database already contains the seed categories and payment
   methods, so pass `--force` on this first copy; it replaces those seed rows.
   Do not use `--force` on a target that holds data you want to keep.
2. Run the copy from an environment that can reach both databases. The app
   image contains the CLI. The example below assumes the old SQLite files were
   copied into the PostgreSQL stack's `/data` volume (for example
   `docker compose -f docker-compose.postgres.yml cp ./data/expenses.db
   expenses:/data/expenses.db`, and the same for `gas.db`); the target URLs are
   already in the container environment:

```bash
docker compose -f docker-compose.postgres.yml run --rm --no-deps expenses \
  python -m app.dbcopy --from sqlite:////data/expenses.db \
  --to "$DATABASE_URL" --force --verify
docker compose -f docker-compose.postgres.yml run --rm --no-deps expenses \
  python -m app.dbcopy --from sqlite:////data/gas.db \
  --to "$FUEL_DATABASE_URL" --force --verify
```

3. Read the report. `--verify` compares per-table counts and a deterministic
   content checksum; a mismatch exits non-zero. `--dry-run` reports what would
   be copied without writing. `--force` replaces existing target rows in one
   transaction and advances PostgreSQL identity sequences only after
   verification passes.
4. Point the app at PostgreSQL (`DATABASE_URL`, `FUEL_DATABASE_URL`), start it,
   check `/api/ready`, the expense list, a fuel entry and a report.
5. Keep the SQLite files untouched until you have used the PostgreSQL
   installation for a while.

Ids, timestamps and offline `client_id` values are preserved exactly. The copy
includes `audit_log`, `expenses.deleted_at`, `expense_id_seq` and
`fx_rates_ccy`, so trash, history and the generic rate cache survive the move.
See `python -m app.dbcopy --help` for the full contract.

## 9. Restore drill (do this once before relying on backups)

1. Take a manual backup (`python -m app.migrate backup` or the Settings button).
2. Copy the whole data volume (or the backup file) to a second, throwaway
   project name; do not restore over the live stack.
3. Start the throwaway stack with the same image version and check:
   - `/api/ready` returns 200;
   - the expense list opens and the newest expense is present;
   - a fuel entry and a monthly report load;
   - row counts match the source (for example the number of expenses before
     and after).
4. Delete the throwaway stack/volume only after the checks pass. Keep the
   original backup.

For PostgreSQL, the equivalent drill restores the `.dump` into a second
database and starts a second app instance pointed at it.

## 10. Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| `/api/ready` 503, `/api/health` 200 | Database unreachable or migration incomplete. Read `docker compose logs expenses`; check `DATABASE_URL`/`FUEL_DATABASE_URL`, the PostgreSQL service health, and that `/data` is writable. |
| "database written by a newer version" | The image is older than the database. Upgrade the image; to downgrade, restore the matching pre-migration backup first. |
| App starts with an empty database after an upgrade | The data mount changed. Set `DATA_VOLUME=./data` (or point the volume at the old data) and restart. Do not initialize a new volume over old data. |
| `pg_dump: server version …` or `pg_restore: not found` | The client tools are older/newer than the server. The image ships `postgresql-client-16`; for a newer external server use a matching client or a matching server version. |
| `permission denied` on `/data` | The container user cannot write the bind mount. Set `PUID`/`PGID` to the folder owner and `chown` the folder; the image defaults to `10001:10001`. |
| Migration failed | The transaction rolled back and a verified backup exists. Capture the logs, fix the cause (usually a custom schema or a missing extension), then retry; restore the backup only if you are rolling back the image. |
| Settings › Currencies rejects a pair | Both codes must be in the fixed 30-currency catalog shown in the dropdown, and the secondary must be empty (single currency) or different from the primary. A stored invalid pair is reported by Settings › Checks; save a valid pair there. |
| Login throttled (429) | Wait for `Retry-After`; a restart clears the in-memory counter. Behind a proxy, make sure it overwrites `X-Forwarded-For`, or the throttle may be keyed on the proxy address. |
| HSTS did not appear | The request did not arrive over HTTPS, or the proxy did not set `X-Forwarded-Proto: https`. See `docs/DEPLOYMENT.md`. |
| Container unhealthy during a large first migration | Increase the health-check `start_period`; the image uses 60 s. Do not delete the volume. |
