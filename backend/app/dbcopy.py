"""Copy a consistent SQLite snapshot into an empty PostgreSQL database.

Examples::

    python -m app.dbcopy --from sqlite:////data/expenses.db --to "$DATABASE_URL" --verify
    python -m app.dbcopy --from sqlite:////data/gas.db --to "$FUEL_DATABASE_URL" --verify

Ids, timestamps and every application table are copied exactly; PostgreSQL
identity sequences are advanced to ``MAX(id)`` afterwards.  ``--verify``
compares per-table counts and a deterministic content checksum and exits
non-zero on any mismatch.

The SQLite source is migrated on a private snapshot first, so pending data
migrations are never skipped.  With ``--force`` the target clear, inserts and
verification all run in one transaction: a failure leaves the target rows
exactly as they were.  PostgreSQL sequence changes are not transactional, so
sequences are reset only after verification has passed; a failed ``--verify``
therefore leaves both the target rows and its identity sequences untouched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path
from typing import Iterable, Sequence

from .db import Database, redact_text, redact_url
from .db.api import Connection, DBError
from .db.manager import effective_main_migrations
from .db.migrations import (
    FUEL_LEGACY_V1,
    HISTORY_TABLE,
    MAIN_LEGACY_V1,
    migration_status,
    upgrade,
)
from .db.urls import is_sqlite_url

# Parents before children.  Tables not listed are appended afterwards; the
# copy still fails if a foreign key is not satisfied, so a new dependency must
# be added here rather than silently copied in the wrong order.
MAIN_ORDER = [
    "categories",
    "cards",
    "payment_methods",
    "trips",
    "fx_rates",
    "expense_id_seq",
    "expenses",
    "daily_allocation",
    "audit_log",
    "settings",
    "budgets",
    "shop_rules",
    "statements",
    "income",
    "goals",
    "goal_contributions",
]
FUEL_ORDER = ["fillups", "settings"]


def _tables(conn: Connection) -> list[str]:
    if conn.dialect.name == "sqlite":
        rows = conn.query(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    else:
        rows = conn.query(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' "
            "ORDER BY table_name"
        )
    return [r[0] for r in rows if r[0] != HISTORY_TABLE]


def _ordered(tables: Iterable[str], fuel: bool) -> list[str]:
    present = set(tables)
    preferred = FUEL_ORDER if fuel else MAIN_ORDER
    result = [t for t in preferred if t in present]
    result.extend(sorted(present - set(result)))
    return result


def _canonical(value) -> str:
    # Include the type so integer 1 and real 1.0 cannot compare equal.
    return f"{type(value).__name__}:{value!r}"


def checksum(conn: Connection, tables: Sequence[str]) -> str:
    """Deterministic checksum independent of column order and DB collation.

    Columns are paired by name (SQLite and the PG baseline intentionally order
    a few columns differently) and rows are sorted by their canonical values
    rather than by a backend-specific collation.
    """
    digest = hashlib.sha256()
    for table in tables:
        cur = conn.execute(f"SELECT * FROM {conn.dialect.quote_ident(table)}")
        columns = [d[0] for d in cur.description]
        order = sorted(range(len(columns)), key=lambda i: columns[i])
        rows = [tuple(_canonical(row[i]) for i in order) for row in cur.fetchall()]
        rows.sort()
        digest.update(table.encode("utf-8") + b"\0")
        digest.update(str(len(rows)).encode("ascii") + b"\0")
        for row in rows:
            digest.update(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            digest.update(b"\n")
    return digest.hexdigest()


def counts(conn: Connection, tables: Sequence[str]) -> dict[str, int]:
    return {
        table: int(conn.scalar(
            f"SELECT COUNT(*) FROM {conn.dialect.quote_ident(table)}"
        ) or 0)
        for table in tables
    }


def _snapshot(source_url: str, directory: Path) -> Connection:
    if not is_sqlite_url(source_url):
        raise DBError("dbcopy currently copies from a SQLite source URL")
    database = Database.from_url(source_url)
    source = database.connect()
    snapshot = directory / "source.db"
    try:
        source.backup(snapshot)
    finally:
        source.close()
    return Database.from_url(f"sqlite:///{snapshot}").connect()


def _source_kind(tables: Sequence[str]) -> str:
    """Classify a source from the tables it has before migration."""
    return "fuel" if "fillups" in tables and "expenses" not in tables else "main"


def _migrate_source(source: Connection, kind: str) -> None:
    """Bring the private snapshot to the current schema before reading rows.

    Copying a stale source would silently skip data migrations (for example the
    v8 ``Hotel`` category) while the target history claims the latest version.
    The snapshot is disposable, so a verified pre-migration backup is neither
    needed nor useful; refuse instead of guessing when it cannot be upgraded.
    """
    if kind == "fuel":
        from .gas import effective_fuel_migrations

        migrations = effective_fuel_migrations(source)
        name, legacy = "gas", FUEL_LEGACY_V1
    else:
        migrations = effective_main_migrations(source)
        name, legacy = "expenses", MAIN_LEGACY_V1
    try:
        upgrade(source, migrations, name=name, backup=False, legacy_v1=legacy)
    except Exception as exc:
        raise DBError(
            f"source SQLite {name} database is not at the current schema and "
            f"could not be migrated automatically: {exc}. Open the source once "
            "with the current app (or run `python -m app.migrate upgrade` on "
            "it) and retry."
        ) from exc


def _target_schema(target: Connection, tables: Sequence[str]) -> str:
    fuel = "fillups" in tables and "expenses" not in tables
    if fuel:
        from .gas import effective_fuel_migrations

        migrations = effective_fuel_migrations(target)
    else:
        migrations = effective_main_migrations(target)
    status = migration_status(target, migrations)
    if not status["complete"] or status["newer"]:
        raise DBError(
            "target schema is not at the current version; run `python -m app.migrate upgrade` "
            f"first (status: current={status['current_version']} latest={status['latest_version']} "
            f"pending={status['pending']} newer={status['newer']})"
        )
    return "fuel" if fuel else "main"


def _assert_empty(target: Connection, tables: Sequence[str]) -> None:
    nonempty = {t: n for t, n in counts(target, tables).items() if n}
    if nonempty:
        raise DBError(
            "target database is not empty (use --force to replace its contents): "
            + ", ".join(f"{t}={n}" for t, n in sorted(nonempty.items()))
        )


def _clear(target: Connection, tables: Sequence[str]) -> None:
    # Transaction-neutral: the caller commits only after the whole copy and
    # its verification succeed, so a failure leaves the target untouched.
    for table in reversed(list(tables)):
        target.execute(f"DELETE FROM {target.dialect.quote_ident(table)}")


def _reset_sequences(target: Connection, tables: Sequence[str]) -> None:
    for table in tables:
        column = target.scalar(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = ? AND column_name = 'id'",
            (table,),
        )
        if not column:
            continue
        sequence = target.scalar("SELECT pg_get_serial_sequence(?, 'id')", (table,))
        if not sequence:
            continue
        maximum = target.scalar(
            f"SELECT MAX(id) FROM {target.dialect.quote_ident(table)}"
        )
        if maximum is None:
            target.execute("SELECT setval(?, 1, false)", (sequence,))
        else:
            target.execute("SELECT setval(?, ?, true)", (sequence, int(maximum)))
    # PostgreSQL sequence changes are NOT transactional: setval() survives a
    # rollback.  The caller must therefore run this only after every check that
    # can reject the copy (verification in particular) has passed.


def copy_database(source_url: str, target_url: str, *, verify: bool = False,
                 dry_run: bool = False, force: bool = False) -> dict:
    with tempfile.TemporaryDirectory(prefix="expenses-dbcopy-") as tmp:
        source = _snapshot(source_url, Path(tmp))
        try:
            present = _tables(source)
            if not present:
                raise DBError("source database has no application tables")
            source_kind = _source_kind(present)
            _migrate_source(source, source_kind)
            source_tables = _ordered(_tables(source), source_kind == "fuel")
            if not source_tables:
                raise DBError("source database has no application tables")
            target = Database.from_url(target_url).connect()
            try:
                if target.dialect.name != "postgresql":
                    raise DBError("dbcopy target must be a PostgreSQL URL")
                kind = _target_schema(target, source_tables)
                tables = _ordered(source_tables, kind == "fuel")
                target_tables = set(_tables(target))
                missing = [t for t in tables if t not in target_tables]
                if missing:
                    raise DBError(f"target is missing tables: {', '.join(missing)}")
                if not dry_run and not force:
                    _assert_empty(target, tables)
                report = {
                    "source": redact_url(source_url),
                    "target": redact_url(target_url),
                    "kind": kind,
                    "tables": tables,
                    "source_counts": counts(source, tables),
                    "dry_run": dry_run,
                }
                if dry_run:
                    return report
                # One transaction for the whole replacement: clear, inserts and
                # verification commit together or not at all.  Previously
                # _clear() committed first and verification ran after the
                # insert commit, so any failure destroyed the target's prior
                # contents.  Sequence resets run last, after verification,
                # because setval() is not rolled back with the transaction.
                with target.transaction():
                    if force:
                        _clear(target, tables)
                    for table in tables:
                        rows = [tuple(r) for r in source.query(
                            f"SELECT * FROM {source.dialect.quote_ident(table)}"
                        )]
                        if not rows:
                            continue
                        columns = [d[0] for d in source.execute(
                            f"SELECT * FROM {source.dialect.quote_ident(table)} LIMIT 1"
                        ).description]
                        names = ", ".join(target.dialect.quote_ident(c) for c in columns)
                        marks = target.dialect.placeholders(len(columns))
                        target.executemany(
                            f"INSERT INTO {target.dialect.quote_ident(table)} "
                            f"({names}) VALUES ({marks})",
                            rows,
                        )
                    report["target_counts"] = counts(target, tables)
                    if verify:
                        source_sum = checksum(source, tables)
                        target_sum = checksum(target, tables)
                        report["source_checksum"] = source_sum
                        report["target_checksum"] = target_sum
                        report["verified"] = (
                            report["source_counts"] == report["target_counts"]
                            and source_sum == target_sum
                        )
                        if not report["verified"]:
                            raise DBError(
                                "copy verification failed: counts or content checksum differ"
                            )
                    # Last operation before commit: setval() is not
                    # transactional, so resetting any earlier would leak the
                    # source maxima into the target on a failed verification.
                    _reset_sequences(target, tables)
                return report
            finally:
                target.close()
        finally:
            source.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.dbcopy", description=__doc__)
    parser.add_argument("--from", dest="source", required=True, help="source sqlite:/// URL")
    parser.add_argument("--to", dest="target", required=True, help="target postgresql:// URL")
    parser.add_argument("--verify", action="store_true", help="compare counts and content checksum")
    parser.add_argument("--dry-run", action="store_true", help="report without writing")
    parser.add_argument("--force", action="store_true", help="replace existing target rows")
    args = parser.parse_args(argv)
    try:
        report = copy_database(
            args.source, args.target, verify=args.verify,
            dry_run=args.dry_run, force=args.force,
        )
    except Exception as exc:
        message = redact_text(str(exc), args.source)
        message = redact_text(message, args.target)
        print(f"dbcopy: {message}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())