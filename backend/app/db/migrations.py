"""Versioned, backend-aware schema migrations with safety rails.

* ``schema_migrations`` is the source of truth in each database.
* Existing SQLite databases are baselined from ``PRAGMA user_version`` without
  re-running their historical schema files.
* A consistent online backup is created and verified before an existing
  database is changed.
* Every migration runs in its own transaction together with its history row
  and ``PRAGMA user_version`` update.
"""
from __future__ import annotations

import hashlib
import logging
import sqlite3
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .api import (
    BackupError,
    Connection,
    MigrationError,
    SchemaTooNewError,
)
from .dialect import now_iso
from .fuel_schema import SCHEMA as FUEL_SCHEMA

log = logging.getLogger(__name__)

APP_DIR = Path(__file__).resolve().parent.parent
SCHEMA_FILE = APP_DIR / "schema.sql"
MIGRATION_FILES = [
    SCHEMA_FILE,
    APP_DIR / "schema_v2.sql",
    APP_DIR / "schema_v3.sql",
    APP_DIR / "schema_v4.sql",
    APP_DIR / "schema_v5.sql",
    APP_DIR / "schema_v6.sql",
    APP_DIR / "schema_v7.sql",
    APP_DIR / "schema_v8.sql",
    APP_DIR / "schema_v9.sql",
    APP_DIR / "schema_v10.sql",
    APP_DIR / "schema_v11.sql",
]

# Raw SQL, kept for compatibility with the original app/tests.
MIGRATIONS: list[str] = [path.read_text() for path in MIGRATION_FILES]
HISTORY_TABLE = "schema_migrations"


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class LegacyV1:
    """How to recognise a pre-versioned database that is really schema v1."""

    tables: frozenset[str]
    required_columns: Mapping[str, frozenset[str]] = field(default_factory=dict)
    forbidden_columns: Mapping[str, frozenset[str]] = field(default_factory=dict)


@dataclass
class MigrationResult:
    database: str
    from_version: int
    to_version: int
    latest_version: int
    fresh: bool = False
    baselined: list[int] = field(default_factory=list)
    applied: list[int] = field(default_factory=list)
    backup_path: Path | None = None

    @property
    def changed(self) -> bool:
        return bool(self.applied or self.baselined)


MAIN_MIGRATIONS: list[Migration] = [
    Migration(i, path.stem, sql) for i, (path, sql) in enumerate(zip(MIGRATION_FILES, MIGRATIONS), start=1)
]
FUEL_MIGRATIONS: list[Migration] = [
    Migration(1, "gas_schema", FUEL_SCHEMA[0]),
    Migration(2, "gas_schema_v2", FUEL_SCHEMA[1]),
    Migration(3, "gas_schema_v3", FUEL_SCHEMA[2]),
    Migration(4, "gas_schema_v4", FUEL_SCHEMA[3]),
]

MAIN_LEGACY_V1 = LegacyV1(
    tables=frozenset({
        "categories", "cards", "payment_methods", "trips", "fx_rates",
        "expenses", "daily_allocation", "settings",
    }),
    required_columns={"expenses": frozenset({"in_italy"})},
    forbidden_columns={"expenses": frozenset({"home_trip"})},
)
FUEL_LEGACY_V1 = LegacyV1(
    tables=frozenset({"fillups", "settings"}),
    forbidden_columns={"fillups": frozenset({"level_after"})},
)


def migration_checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


def _is_sqlite(conn: Connection) -> bool:
    return conn.dialect.name == "sqlite"


def history_exists(conn: Connection) -> bool:
    if _is_sqlite(conn):
        return conn.scalar(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (HISTORY_TABLE,)
        ) is not None
    return conn.scalar(
        "SELECT 1 FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?",
        (HISTORY_TABLE,),
    ) is not None


def _history_table_ddl() -> str:
    return f"""CREATE TABLE IF NOT EXISTS {HISTORY_TABLE} (
               version    INTEGER PRIMARY KEY,
               name       TEXT NOT NULL,
               backend    TEXT NOT NULL,
               checksum   TEXT NOT NULL,
               applied_at TEXT NOT NULL
           )"""


def ensure_history_table(conn: Connection) -> None:
    conn.execute(_history_table_ddl())


def applied_migrations(conn: Connection) -> dict[int, dict]:
    if not history_exists(conn):
        return {}
    return {
        int(row["version"]): dict(row)
        for row in conn.query(f"SELECT * FROM {HISTORY_TABLE} ORDER BY version")
    }


def user_version(conn: Connection) -> int:
    if not _is_sqlite(conn):
        return 0
    return int(conn.scalar("PRAGMA user_version") or 0)


def set_user_version(conn: Connection, version: int) -> None:
    if _is_sqlite(conn):
        conn.execute(f"PRAGMA user_version = {int(version)}")


def user_tables(conn: Connection) -> list[str]:
    if _is_sqlite(conn):
        return [r[0] for r in conn.query(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
    return [r[0] for r in conn.query(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' ORDER BY table_name"
    )]


def table_columns(conn: Connection, table: str) -> set[str]:
    if _is_sqlite(conn):
        return {r[1] for r in conn.query(f"PRAGMA table_info({conn.dialect.quote_ident(table)})")}
    return {r[0] for r in conn.query(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = ?", (table,)
    )}


def matches_legacy_v1(conn: Connection, spec: LegacyV1) -> bool:
    tables = set(user_tables(conn)) - {HISTORY_TABLE}
    if tables != set(spec.tables):
        return False
    for table, required in spec.required_columns.items():
        if not set(required) <= table_columns(conn, table):
            return False
    for table, forbidden in spec.forbidden_columns.items():
        if set(forbidden) & table_columns(conn, table):
            return False
    return True


def _history_insert_sql(migration: Migration, backend: str, applied_at: str) -> str:
    def lit(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    return (
        f"INSERT INTO {HISTORY_TABLE}(version, name, backend, checksum, applied_at) VALUES ("
        f"{migration.version}, {lit(migration.name)}, {lit(backend)}, "
        f"{lit(migration.checksum)}, {lit(applied_at)})"
    )


def _record_baseline(conn: Connection, versions: Sequence[int], by_version: Mapping[int, Migration],
                     backend: str) -> None:
    if not versions:
        return
    stamp = now_iso()
    sql = conn.dialect.upsert(
        HISTORY_TABLE,
        ["version", "name", "backend", "checksum", "applied_at"],
        ["version"],
        ignore=True,
    )
    with conn.transaction():
        for version in versions:
            migration = by_version[version]
            conn.execute(sql, (version, migration.name, backend, migration.checksum, stamp))


def _default_backup_dir() -> Path:
    from ..config import get_settings

    return get_settings().backup_dir


def _table_counts(conn: Connection, tables: Iterable[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in tables:
        counts[table] = int(conn.scalar(
            f"SELECT COUNT(*) FROM {conn.dialect.quote_ident(table)}"
        ) or 0)
    return counts


def verify_backup(source: Connection, backup_path: str | Path) -> dict[str, int]:
    """Verify a backup using the source backend's native checker."""
    path = Path(backup_path)
    if not _is_sqlite(source):
        if not path.is_file() or path.stat().st_size == 0:
            raise BackupError(f"Backup {path} is missing or empty")
        try:
            result = subprocess.run(
                ["pg_restore", "--list", str(path)],
                capture_output=True, text=True, timeout=120,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise BackupError(f"pg_restore could not verify {path}: {exc}") from exc
        if result.returncode != 0:
            raise BackupError(
                f"Backup {path} failed pg_restore --list: "
                f"{(result.stderr or '').strip() or result.returncode}"
            )
        listing = result.stdout or ""
        if "TABLE" not in listing and "SEQUENCE" not in listing:
            raise BackupError(f"Backup {path} has no schema objects in pg_restore --list")
        return {}
    # SQLite: integrity_check and per-table row counts.
    if not path.is_file() or path.stat().st_size == 0:
        raise BackupError(f"Backup {path} is missing or empty")
    try:
        raw = sqlite3.connect(str(path))
    except sqlite3.Error as exc:
        raise BackupError(f"Backup {path} could not be opened: {exc}") from exc
    try:
        try:
            result = raw.execute("PRAGMA integrity_check").fetchone()
        except sqlite3.Error as exc:
            raise BackupError(f"Backup {path} failed integrity_check: {exc}") from exc
        if not result or str(result[0]).lower() != "ok":
            raise BackupError(f"Backup {path} failed integrity_check: {result!r}")
        dest_tables = [r[0] for r in raw.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        source_tables = user_tables(source)
        if set(dest_tables) != set(source_tables):
            raise BackupError(
                f"Backup {path} table set differs: source={source_tables}, backup={dest_tables}"
            )
        dest_counts = {
            table: int(raw.execute(
                f'SELECT COUNT(*) FROM "{table.replace(chr(34), chr(34) * 2)}"'
            ).fetchone()[0])
            for table in dest_tables
        }
        source_counts = _table_counts(source, source_tables)
        if dest_counts != source_counts:
            raise BackupError(
                f"Backup {path} row counts differ: source={source_counts}, backup={dest_counts}"
            )
        return dest_counts
    finally:
        raw.close()


def connection_label(conn: Connection, fallback: str = "expenses") -> str:
    """Short name used for backup files (the database file stem when known)."""
    database = getattr(conn, "_database", None)
    path = getattr(database, "path", None)
    if path and path != ":memory:":
        stem = Path(path).stem
        if stem:
            return stem
    return fallback


def create_verified_backup(conn: Connection, backup_dir: str | Path, name: str,
                           from_version: int) -> Path:
    """Online backup + integrity check + row-count verification.

    The backup is named for the schema version the database has *before* the
    migration.  Raises :class:`BackupError` and removes the bad file if
    verification fails; callers must not migrate in that case.

    SQLite uses the online backup API plus integrity/row-count checks;
    PostgreSQL uses ``pg_dump --format=custom`` verified by ``pg_restore --list``.
    """
    if not _is_sqlite(conn) and conn.dialect.name != "postgresql":
        raise BackupError(
            f"verified pre-migration backups are not implemented for backend "
            f"'{conn.dialect.name}'; refusing to migrate {name} without one"
        )
    directory = Path(backup_dir)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S%f")
    suffix = ".db" if _is_sqlite(conn) else ".dump"
    path = directory / f"{name}-premigrate-v{from_version}-{stamp}{suffix}"
    try:
        # sqlite3's backup API can block forever if the source connection has
        # an open write transaction (seen with an uncommitted fixture).  The
        # migration's executescript() would commit it anyway, so make the
        # transaction boundary explicit and include those writes in the copy.
        if conn.in_transaction:
            conn.commit()
        conn.backup(path)
        verify_backup(conn, path)
    except Exception as exc:
        try:
            path.unlink()
        except OSError:
            pass
        log.error("Pre-migration backup of %s (v%d) failed verification: %s", name, from_version, exc)
        raise
    log.info("Pre-migration backup of %s (v%d): %s", name, from_version, path)
    return path


def migration_status(conn: Connection, migrations: Sequence[Migration] | None = None, *,
                     legacy_v1: LegacyV1 | None = None) -> dict:
    """Read-only migration state for readiness checks and the CLI.

    ``legacy_v1`` lets a caller recognise a pre-versioned v1 database without
    writing anything, so status does not misleadingly report versions 1..N as
    pending when only 2..N would actually run.
    """
    if migrations is None:
        if _is_sqlite(conn):
            migrations = MAIN_MIGRATIONS
        else:
            from .manager import effective_main_migrations

            migrations = effective_main_migrations(conn)
    migrations = list(migrations)
    if migrations and isinstance(migrations[0], str):
        migrations = [
            Migration(i, f"migration_v{i}", sql) for i, sql in enumerate(migrations, start=1)
        ]
    by_version = {m.version: m for m in migrations}
    latest = max(by_version, default=0)
    uv = user_version(conn)
    hist = history_exists(conn)
    applied = applied_migrations(conn) if hist else {}
    known = {v for v in applied if v <= latest}
    current = max([uv, *known], default=0)
    newer = max([uv, *applied.keys()], default=0) > latest

    legacy = False
    if not newer and uv == 0 and not known and legacy_v1 is not None:
        tables = set(user_tables(conn)) - {HISTORY_TABLE}
        if tables and matches_legacy_v1(conn, legacy_v1):
            current = 1
            legacy = True

    checksum_mismatches = sorted(
        version for version, row in applied.items()
        if version in by_version and row.get("checksum") != by_version[version].checksum
    )
    pending = [v for v in sorted(by_version) if v > current]
    # Versions are logical, not necessarily contiguous: a server backend may
    # start at a single baseline (e.g. PostgreSQL v8) without SQLite's v1-v7.
    required = [v for v in sorted(by_version) if v <= current]
    complete = (
        hist
        and not newer
        and not checksum_mismatches
        and current == latest
        and all(v in applied for v in required)
    )
    return {
        "backend": conn.dialect.name,
        "user_version": uv,
        "current_version": current,
        "latest_version": latest,
        "history_exists": hist,
        "applied": sorted(applied),
        "pending": pending,
        "newer": newer,
        "checksum_mismatches": checksum_mismatches,
        "legacy_v1": legacy,
        "complete": complete,
    }


def upgrade(conn: Connection, migrations: Sequence[Migration] | None = None, *,
            name: str = "expenses", backup: bool = True,
            backup_dir: str | Path | None = None,
            legacy_v1: LegacyV1 | None = None) -> MigrationResult:
    """Bring ``conn`` to the latest schema, safely.

    Existing SQLite databases at ``user_version = N`` are baselined: the defined
    migrations up to N are recorded without executing their SQL.  Fresh
    databases are created from scratch (the caller seeds them).  A newer
    database raises :class:`SchemaTooNewError` before anything is written.
    """
    if migrations is None:
        if _is_sqlite(conn):
            migrations = MAIN_MIGRATIONS
        else:
            from .manager import effective_main_migrations

            migrations = effective_main_migrations(conn)
    migrations = list(migrations)
    if migrations and isinstance(migrations[0], str):
        migrations = [
            Migration(i, f"{name}_v{i}", sql) for i, sql in enumerate(migrations, start=1)
        ]
    by_version = {m.version: m for m in migrations}
    latest = max(by_version, default=0)
    backend = conn.dialect.name

    uv = user_version(conn)
    hist = history_exists(conn)
    applied = applied_migrations(conn) if hist else {}

    newer_versions = [v for v in [uv, *applied.keys()] if v > latest]
    if newer_versions:
        found = max(newer_versions)
        raise SchemaTooNewError(
            f"{name} database schema is v{found}, but this build only knows v{latest}. "
            "A newer version of the app wrote this database. Refusing to start to avoid "
            "data loss: upgrade the app (or restore an older backup) instead of downgrading."
        )
    for version, row in applied.items():
        migration = by_version.get(version)
        if migration is not None and row.get("checksum") != migration.checksum:
            raise MigrationError(
                f"{name} migration v{version} ({migration.name}) checksum does not match "
                "the migration recorded in this database; refusing to start"
            )

    known = {v for v in applied if v <= latest}
    current = max([uv, *known], default=0)
    tables = set(user_tables(conn)) - {HISTORY_TABLE}
    fresh = uv == 0 and not known and not tables

    baseline: set[int] = set()
    if uv == 0 and not known and tables:
        if legacy_v1 is None or not matches_legacy_v1(conn, legacy_v1):
            raise MigrationError(
                f"{name} database has tables but no schema version and does not match "
                "a known v1 schema; refusing to guess. Restore a backup or set the version."
            )
        uv = 1
        current = 1
        # A backend may start its migration history at a later baseline
        # (PostgreSQL's main baseline is version 8, fuel's is version 2), so
        # only record v1 when this migration list actually defines it.
        if 1 in by_version:
            baseline.add(1)

    # SQLite's user_version is a contiguous historical record: every defined
    # migration up to it can be baselined without re-running.  Other backends
    # may use sparse version numbers (a single v8 baseline, for example), so
    # only the versions present in this migration list are required.
    baseline.update(v for v in by_version if v <= uv and v not in known)
    effective_known = set(known) | baseline
    current = max([uv, *effective_known], default=0)
    missing = [
        v for v in sorted(by_version)
        if v <= current and v not in effective_known
    ]
    if missing:
        raise MigrationError(
            f"{name} migration history has gaps at versions {missing}; refusing to start"
        )
    baseline_versions = sorted(baseline)
    pending = [by_version[v] for v in sorted(by_version) if v > current]
    from_version = current

    backup_path: Path | None = None
    if pending and not fresh:
        # Refuse before changing transaction state when a backend has no
        # verified-backup implementation; a safety check must not have side
        # effects of its own.
        # A pending migration is about to run; its first executescript() would
        # commit an open transaction implicitly.  Commit explicitly so the
        # verified backup includes exactly the state that will be migrated.
        if conn.in_transaction:
            conn.commit()
        if backup:
            backup_path = create_verified_backup(
                conn, backup_dir if backup_dir is not None else _default_backup_dir(),
                connection_label(conn, name), current,
            )

    # Baseline rows need the table up front.  For a brand-new database the
    # first migration creates it inside its own transaction, so a failed first
    # migration leaves no half-created bookkeeping behind.
    if baseline_versions:
        ensure_history_table(conn)
        _record_baseline(conn, baseline_versions, by_version, backend)
    elif not pending and not hist:
        with conn.transaction():
            ensure_history_table(conn)
    if user_version(conn) != current:
        set_user_version(conn, current)

    applied_now: list[int] = []
    for migration in pending:
        # ``PRAGMA user_version`` is SQLite's compatibility mirror of the
        # history table; other backends carry the version only in
        # ``schema_migrations``.
        version_pragma = (
            f"PRAGMA user_version = {migration.version};\n" if _is_sqlite(conn) else ""
        )
        script = (
            "BEGIN;\n"
            f"{_history_table_ddl()};\n"
            f"{migration.sql}\n"
            f"{version_pragma}"
            f"{_history_insert_sql(migration, backend, now_iso())};\n"
            "COMMIT;"
        )
        try:
            conn.executescript(script)
        except Exception as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            log.error("%s migration to v%d failed and was rolled back: %s", name, migration.version, exc)
            raise MigrationError(
                f"{name} migration v{migration.version} ({migration.name}) failed: {exc}. "
                f"The database was left at version {current}."
                + (f" Verified backup: {backup_path}" if backup_path else "")
            ) from exc
        applied_now.append(migration.version)
        previous = current
        current = migration.version
        log.info("%s schema v%d -> v%d", name, previous, current)

    if baseline_versions:
        log.info("%s schema baseline recorded for versions %s", name, baseline_versions)
    return MigrationResult(
        database=name,
        from_version=from_version,
        to_version=current,
        latest_version=latest,
        fresh=fresh,
        baselined=baseline_versions,
        applied=applied_now,
        backup_path=backup_path,
    )


def backup_database(conn: Connection, destination: str | Path) -> Path:
    """Consistent copy used by the nightly backup job (no verification step)."""
    path = Path(destination)
    conn.backup(path)
    return path


def check_readiness() -> dict:
    """Public readiness: both databases reachable and fully migrated."""
    from ..gas import effective_fuel_migrations
    from ..version import get_version
    from .manager import effective_main_migrations, get_database, get_fuel_database

    checks: dict[str, dict] = {}
    overall = True
    main_db = get_database()
    fuel_db = get_fuel_database()
    for name, database, migrations, legacy_v1 in (
        ("main", main_db, effective_main_migrations(main_db), MAIN_LEGACY_V1),
        ("fuel", fuel_db, effective_fuel_migrations(fuel_db), FUEL_LEGACY_V1),
    ):
        try:
            path = getattr(database, "path", None)
            if path and path != ":memory:" and not Path(path).exists():
                raise MigrationError("database file does not exist")
            conn = database.connect()
            try:
                conn.scalar("SELECT 1")
                status = migration_status(conn, migrations, legacy_v1=legacy_v1)
            finally:
                conn.close()
            ok = bool(status["complete"] and not status["newer"])
            checks[name] = {"ok": ok, **status}
        except Exception as exc:  # noqa: BLE001 - probe must never leak a connection URL/password
            ok = False
            log.warning("readiness check for %s failed: %s", name, type(exc).__name__)
            checks[name] = {"ok": False, "error": "database not ready"}
        overall = overall and ok
    return {"ok": overall, "version": get_version(), "checks": checks}