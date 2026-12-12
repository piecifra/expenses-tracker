"""Backend-aware baseline migrations.

SQLite keeps the original immutable v1..v8 / fuel v1..v2 files.  PostgreSQL
starts at the matching *logical* version (main v8, fuel v2) with one baseline
that creates the complete schema and no seed data; future migrations are
shared when portable or added per backend.
"""
from __future__ import annotations

from pathlib import Path
from typing import Sequence

from .migrations import Migration

APP_DIR = Path(__file__).resolve().parent.parent
PG_MAIN_BASELINE = Migration(
    8, "schema_pg_v8", (APP_DIR / "schema_pg_v8.sql").read_text()
)
PG_FUEL_BASELINE = Migration(
    2, "fuel_schema_pg_v2", (APP_DIR / "fuel_schema_pg_v2.sql").read_text()
)
# Future migrations that need PostgreSQL-specific SQL (identity columns,
# server defaults, …).  Versions not listed here use the shared migration.
PG_MAIN_FUTURE = {
    9: Migration(9, "schema_pg_v9", (APP_DIR / "schema_pg_v9.sql").read_text()),
    10: Migration(10, "schema_pg_v10", (APP_DIR / "schema_pg_v10.sql").read_text()),
    11: Migration(11, "schema_pg_v11", (APP_DIR / "schema_pg_v11.sql").read_text()),
}
PG_FUEL_FUTURE = {
    3: Migration(3, "fuel_schema_pg_v3", (APP_DIR / "fuel_schema_pg_v3.sql").read_text()),
    4: Migration(4, "fuel_schema_pg_v4", (APP_DIR / "fuel_schema_pg_v4.sql").read_text()),
}


def is_postgres(conn) -> bool:
    return getattr(getattr(conn, "dialect", None), "name", "") == "postgresql"


def with_future(baseline: Migration, migrations: Sequence[Migration],
                overrides: dict[int, Migration] | None = None) -> list[Migration]:
    """Baseline plus caller/future migrations newer than the baseline.

    A backend-specific definition replaces the shared SQL for the same logical
    version, so SQLite and PostgreSQL keep identical version numbers while each
    gets valid native DDL.
    """
    overrides = overrides or {}
    future = [
        overrides.get(m.version, m)
        for m in migrations
        if m.version > baseline.version
    ]
    return [baseline, *future]
