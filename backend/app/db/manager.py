"""Application database lifecycle: connections, per-request dependencies, seeding."""
from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache
import os
from pathlib import Path
import sys
from typing import Iterator, Sequence
from zoneinfo import ZoneInfo

from .api import Connection, Database
from .dialect import now_iso_ms
from .migrations import (
    MAIN_LEGACY_V1,
    MAIN_MIGRATIONS,
    MIGRATION_FILES,
    Migration,
    MigrationResult,
    upgrade,
)
from .sqlite import SQLiteDatabase
from .urls import sqlite_url_for_path

# First-run defaults, taken from the Google Sheet.
SEED_CATEGORIES = [
    # name, color, essential, is_travel, is_rent
    ("Rent", "#6c5ce7", 1, 0, 1),
    ("Bills & Utilities", "#0984e3", 1, 0, 0),
    ("Groceries", "#00b894", 1, 0, 0),
    ("Car", "#636e72", 1, 0, 0),
    ("Parking", "#b2bec3", 1, 0, 0),
    ("Transportation", "#00cec9", 1, 0, 0),
    ("Food", "#e17055", 0, 0, 0),
    ("Shopping", "#fdcb6e", 0, 0, 0),
    ("Travel", "#e84393", 0, 1, 0),
    ("Hotel", "#fd79a8", 0, 0, 0),
    ("Entertainment", "#a29bfe", 0, 0, 0),
    ("Charity", "#55efc4", 0, 0, 0),
]
SEED_PAYMENT_METHODS = [
    # name, included in the statement check (cards; not cash or the rent account)
    ("Card A", 1),
    ("Card B", 1),
    ("Card C", 1),
    ("Card D", 1),
    ("Card E", 1),
    ("Bank A", 1),
    ("Card F", 1),
    ("Cash", 0),
    ("Bank B", 0),
]


@lru_cache(maxsize=16)
def _database_for(url: str, timeout: float) -> Database:
    return Database.from_url(url, timeout=timeout)


def get_database() -> Database:
    from ..config import get_settings

    s = get_settings()
    return _database_for(s.database_url, s.db_connect_timeout)


def get_fuel_database() -> Database:
    from ..config import get_settings

    s = get_settings()
    return _database_for(s.fuel_database_url, s.db_connect_timeout)


def _env_timeout() -> float:
    """Timeout for an explicit path without requiring DATA_DIR to be writable."""
    try:
        return float(os.environ.get("DB_CONNECT_TIMEOUT", "10"))
    except ValueError:
        return 10.0


def connect(path: str | Path | None = None) -> Connection:
    """Open the main database (or a specific SQLite file, for tests/tools)."""
    if path:
        return SQLiteDatabase(sqlite_url_for_path(path), timeout=_env_timeout()).connect()
    return get_database().connect()


def connect_fuel(path: str | Path | None = None) -> Connection:
    if path:
        return SQLiteDatabase(sqlite_url_for_path(path), timeout=_env_timeout()).connect()
    return get_fuel_database().connect()


def get_db() -> Iterator[Connection]:
    """FastAPI dependency: one connection per request."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def get_fuel_db() -> Iterator[Connection]:
    conn = connect_fuel()
    try:
        yield conn
    finally:
        conn.close()


_ORIGINAL_MAIN_SQL = tuple(m.sql for m in MAIN_MIGRATIONS)


def _current_main_migrations() -> Sequence[Migration]:
    """Use the live ``db.MIGRATIONS`` list (tests/operators may extend it).

    The canonical objects are rebuilt only when the public list is rebound or
    edited; normal startup keeps the immutable parsed migration objects.
    """
    from . import migrations as migration_module

    package = sys.modules.get(__package__)
    public = getattr(package, "MIGRATIONS", None)
    module = migration_module.MIGRATIONS
    source = None
    if public is not None and tuple(public) != _ORIGINAL_MAIN_SQL:
        source = public
    elif tuple(module) != _ORIGINAL_MAIN_SQL:
        source = module
    if source is None:
        return MAIN_MIGRATIONS
    names = [path.stem for path in MIGRATION_FILES]
    return [
        Migration(i, names[i - 1] if i <= len(names) else f"migration_v{i}", sql)
        for i, sql in enumerate(source, start=1)
    ]


def effective_main_migrations(conn: Connection | None = None) -> Sequence[Migration]:
    """The migration list for the selected backend.

    PostgreSQL has a single v8 baseline plus any future migrations (v9+);
    SQLite keeps the original v1..v8 files.  A caller may pass ``conn`` when the
    configured database has not been opened yet.
    """
    migrations = _current_main_migrations()
    backend = conn.dialect.name if conn is not None else get_database().dialect.name
    if backend == "postgresql":
        from .pg_migrations import PG_MAIN_BASELINE, PG_MAIN_FUTURE, with_future

        return with_future(PG_MAIN_BASELINE, migrations, PG_MAIN_FUTURE)
    return migrations


def migrate(conn: Connection, migrations: Sequence[Migration] | None = None, *,
            backup: bool = True, backup_dir: str | Path | None = None,
            name: str = "expenses", seed_fresh: bool | None = None) -> MigrationResult:
    """Main-database migration entry point (kept compatible with the old API).

    A caller-supplied migration list is a rehearsal/extension, not necessarily
    the main schema, so it does not implicitly seed the category/payment-method
    defaults.  Pass ``seed_fresh=True`` to opt in.
    """
    caller_supplied = migrations is not None
    if migrations is None:
        migrations = effective_main_migrations(conn)
    elif migrations and isinstance(migrations[0], str):
        migrations = [
            Migration(i, f"migration_v{i}", sql) for i, sql in enumerate(migrations, start=1)
        ]
    result = upgrade(
        conn,
        migrations,
        name=name,
        backup=backup,
        backup_dir=backup_dir,
        legacy_v1=MAIN_LEGACY_V1,
    )
    if result.fresh and (seed_fresh if seed_fresh is not None else not caller_supplied):
        seed(conn)
    return result


def init_db() -> None:
    conn = connect()
    try:
        migrate(conn)
    finally:
        conn.close()


def seed(conn: Connection) -> None:
    with conn.transaction():
        if conn.scalar("SELECT COUNT(*) FROM categories"):
            return
        for sort, (name, color, essential, travel, rent) in enumerate(SEED_CATEGORIES):
            conn.execute(
                "INSERT INTO categories(name, color, essential, is_travel, is_rent, sort) "
                "VALUES (?,?,?,?,?,?)",
                (name, color, essential, travel, rent, sort),
            )
        for sort, (name, is_card) in enumerate(SEED_PAYMENT_METHODS):
            conn.execute(
                "INSERT INTO payment_methods(name, is_card, sort) VALUES (?, ?, ?)",
                (name, is_card, sort),
            )


def now_local() -> datetime:
    from ..config import get_settings

    return datetime.now(ZoneInfo(get_settings().tz))


def today() -> date:
    return now_local().date()


def rows(cur) -> list[dict]:
    return [dict(r) for r in cur.fetchall()]


def sync_hometown(conn: Connection) -> None:
    """Keep "hometown visit" consistent: a trip with any hometown expense is a hometown trip, and all
    expenses of a hometown trip are hometown expenses. Caller commits."""
    conn.execute(
        "UPDATE trips SET hometown = 1 WHERE hometown = 0 AND id IN "
        "(SELECT trip_id FROM expenses WHERE home_trip = 1 AND trip_id IS NOT NULL "
        "AND deleted_at IS NULL)"
    )
    conn.execute(
        "UPDATE expenses SET home_trip = 1 WHERE home_trip = 0 AND deleted_at IS NULL "
        "AND trip_id IN (SELECT id FROM trips WHERE hometown = 1)"
    )


def touch(conn: Connection) -> None:
    """Remember when data last changed (used for HTTP caching)."""
    conn.execute(
        conn.dialect.upsert(
            "settings", ["key", "value"], ["key"], update_columns=["value"]
        ),
        ("last_modified", now_iso_ms()),
    )


def last_modified(conn: Connection) -> str:
    value = conn.scalar("SELECT value FROM settings WHERE key = 'last_modified'")
    return value if value else "0"