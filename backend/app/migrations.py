"""Compatibility/operator imports for the migration framework.

The implementation lives in :mod:`app.db.migrations`; this module keeps the
short import path used by scripts and older tests.
"""
from __future__ import annotations

from pathlib import Path

from .db.migrations import (  # noqa: F401
    BackupError,
    Migration,
    MigrationError,
    MigrationResult,
    SchemaTooNewError,
    applied_migrations,
    backup_database,
    check_readiness,
    connection_label,
    create_verified_backup,
    ensure_history_table,
    migration_checksum,
    migration_status,
    upgrade,
    user_version,
    verify_backup,
)


def run_migrations(conn, migrations, *, label: str = "expenses") -> MigrationResult:
    """Bring ``conn`` to the version described by a list of SQL strings."""
    parsed = [
        Migration(i, f"{label}_v{i}", sql) if isinstance(sql, str) else sql
        for i, sql in enumerate(migrations, start=1)
    ]
    return upgrade(conn, parsed, name=label, legacy_v1=None)


def backup_before_migration(conn, label: str, from_version: int) -> Path:
    """Compatibility helper: verified pre-migration backup in the backup dir."""
    from .config import get_settings

    return create_verified_backup(conn, get_settings().backup_dir, label, from_version)
