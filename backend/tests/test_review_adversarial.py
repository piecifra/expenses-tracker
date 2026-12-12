"""Adversarial checks added by the independent review.

These cover gaps left by the original suite: truncated/corrupt backup files,
history tampering on PostgreSQL, password redaction in connection failures,
empty/legacy copy sources and the atomicity of ``dbcopy --force``.

The dbcopy regression tests cover the data-safety fixes: stale SQLite sources
are migrated/refused and ``--force`` failures are atomic. Additional tests cover
the matching sequence guarantee: a failed ``--verify --force`` must not leak
non-transactional ``setval()`` changes into the target.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from app import db, dbcopy
from app.db.migrations import Migration

PG_ONLY = pytest.mark.skipif(
    os.environ.get("EXPENSES_TEST_POSTGRESQL") != "1",
    reason="set TEST_DATABASE_URL (or DATABASE_URL) to run PostgreSQL tests",
)


def _apply(conn, scripts):
    for version, sql in enumerate(scripts, start=1):
        conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")


def _truncate(path: Path) -> None:
    data = path.read_bytes()
    path.write_bytes(data[: max(1, len(data) // 2)])


# ---------------------------------------------------------------- backups
def test_sqlite_truncated_backup_is_rejected(tmp_path):
    conn = db.connect(tmp_path / "verify.db")
    try:
        db.migrate(conn, backup=False)
        backup = db.create_verified_backup(conn, tmp_path / "backups", "review", 8)
        _truncate(backup)
        with pytest.raises(db.BackupError, match="integrity_check"):
            db.verify_backup(conn, backup)
    finally:
        conn.close()


def test_sqlite_corrupt_backup_aborts_migration_and_is_removed(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "corrupt.db")
    try:
        db.migrate(conn, backup=False)
        conn.execute("INSERT INTO categories(name, color) VALUES ('Keep', '#123456')")
        conn.commit()

        def write_garbage(destination):
            Path(destination).write_bytes(b"not a sqlite backup")

        monkeypatch.setattr(conn, "backup", write_garbage)
        # Use a version newer than every shipped migration: v9 is now a real
        # schema version, so reusing its number would be rejected as a checksum
        # conflict before the backup path under test is reached.
        next_version = max(m.version for m in db.MAIN_MIGRATIONS) + 1
        pending = [
            *db.MAIN_MIGRATIONS,
            Migration(next_version, "review_future", "CREATE TABLE should_not_exist(id INTEGER);"),
        ]
        backup_dir = tmp_path / "backups"
        with pytest.raises(db.BackupError):
            db.upgrade(conn, pending, backup_dir=backup_dir)

        assert conn.scalar("PRAGMA user_version") == max(m.version for m in db.MAIN_MIGRATIONS)
        assert conn.scalar("SELECT COUNT(*) FROM categories WHERE name='Keep'") == 1
        assert conn.scalar(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='should_not_exist'"
        ) == 0
        assert list(backup_dir.glob("*")) == []
    finally:
        conn.close()


@PG_ONLY
def test_postgres_truncated_and_garbage_dump_are_rejected(pg_urls, tmp_path):
    conn = db.Database.from_url(pg_urls["main"]).connect()
    try:
        dump = tmp_path / "review.dump"
        conn.backup(dump)
        assert dump.stat().st_size > 0

        truncated = tmp_path / "truncated.dump"
        truncated.write_bytes(dump.read_bytes())
        _truncate(truncated)
        with pytest.raises(db.BackupError):
            db.verify_backup(conn, truncated)

        garbage = tmp_path / "garbage.dump"
        garbage.write_text("not a postgres archive")
        with pytest.raises(db.BackupError):
            db.verify_backup(conn, garbage)
    finally:
        conn.close()


# ------------------------------------------------------------ history data
@PG_ONLY
def test_postgres_checksum_tampering_is_refused(pg_urls):
    conn = db.Database.from_url(pg_urls["main"]).connect()
    try:
        conn.execute(
            "UPDATE schema_migrations SET checksum='tampered' WHERE version=8"
        )
        conn.commit()

        status = db.migration_status(conn, db.effective_main_migrations(conn))
        assert status["complete"] is False
        assert status["checksum_mismatches"] == [8]
        with pytest.raises(db.MigrationError, match="checksum"):
            db.migrate(conn)
    finally:
        conn.close()


# --------------------------------------------------------------- security
def test_postgres_connection_error_redacts_password():
    secret = "S3cr3t-Passw0rd-review"
    url = f"postgresql://expenses:{secret}@127.0.0.1:1/expenses"
    with pytest.raises(db.DBError) as excinfo:
        db.Database.from_url(url, timeout=1).connect()
    assert secret not in str(excinfo.value)
    assert secret not in repr(db.Database.from_url(url))
    assert "***" in repr(db.Database.from_url(url))


# ------------------------------------------------------------------ dbcopy
@PG_ONLY
def test_dbcopy_refuses_unmigrated_target(pg_urls, tmp_path):
    source_path = tmp_path / "source.db"
    source = db.connect(source_path)
    try:
        db.migrate(source, backup=False)
    finally:
        source.close()

    target = db.Database.from_url(pg_urls["main"]).connect()
    try:
        target.execute("DROP SCHEMA public CASCADE")
        target.execute("CREATE SCHEMA public")
        target.commit()
        with pytest.raises(db.DBError, match="target schema is not at the current version"):
            dbcopy.copy_database(f"sqlite:///{source_path}", pg_urls["main"], verify=True)
        assert target.scalar(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema='public' AND table_type='BASE TABLE'"
        ) == 0
    finally:
        target.close()


@PG_ONLY
def test_dbcopy_refuses_empty_source(pg_urls, tmp_path):
    empty_path = tmp_path / "empty.db"
    empty_path.write_bytes(b"")
    with pytest.raises(db.DBError, match="no application tables"):
        dbcopy.copy_database(f"sqlite:///{empty_path}", pg_urls["main"], verify=True)


@PG_ONLY
def test_dbcopy_force_failure_preserves_target(pg_urls, tmp_path):
    target = db.Database.from_url(pg_urls["main"]).connect()
    try:
        before = target.scalar("SELECT COUNT(*) FROM categories")
        target.execute("INSERT INTO settings(key, value) VALUES ('review_marker', 'before')")
        target.commit()
        assert before > 0
    finally:
        target.close()

    source_path = tmp_path / "orphan.db"
    source = db.connect(source_path)
    try:
        db.migrate(source, backup=False)
        # A legacy/imported SQLite file can contain broken references when FKs
        # were disabled; PostgreSQL rightly refuses the row mid-copy.
        source.execute("PRAGMA foreign_keys=OFF")
        source.execute(
            "INSERT INTO expenses(name, amount, currency, date, fx_chf_eur, "
            "amount_chf, amount_eur, category_id) VALUES "
            "('Orphan', 10, 'CHF', '2026-01-01', 1.0, 10, 10, 99999)"
        )
        source.commit()
    finally:
        source.close()

    with pytest.raises(db.IntegrityError):
        dbcopy.copy_database(
            f"sqlite:///{source_path}", pg_urls["main"], verify=True, force=True
        )

    target = db.Database.from_url(pg_urls["main"]).connect()
    try:
        assert target.scalar("SELECT COUNT(*) FROM categories") == before
        assert target.scalar(
            "SELECT value FROM settings WHERE key='review_marker'"
        ) == "before"
    finally:
        target.close()


@PG_ONLY
def test_dbcopy_verify_failure_rolls_back_target(pg_urls, tmp_path, monkeypatch):
    target = db.Database.from_url(pg_urls["main"]).connect()
    try:
        target.execute("UPDATE categories SET name='ReviewKeep' WHERE id=(SELECT MIN(id) FROM categories)")
        target.execute("INSERT INTO settings(key, value) VALUES ('review_marker', 'before')")
        target.commit()
        tables = dbcopy._ordered(dbcopy._tables(target), False)
        before = dbcopy.counts(target, tables)
    finally:
        target.close()

    source_path = tmp_path / "verify-mismatch.db"
    source = db.connect(source_path)
    try:
        db.migrate(source, backup=False)
        source.execute("INSERT INTO settings(key, value) VALUES ('review_marker', 'after')")
        source.commit()
    finally:
        source.close()

    real_checksum = dbcopy.checksum

    def mismatch(conn, tables):
        value = real_checksum(conn, tables)
        return "0" * 64 if conn.dialect.name == "postgresql" else value

    monkeypatch.setattr(dbcopy, "checksum", mismatch)
    with pytest.raises(db.DBError, match="verification failed"):
        dbcopy.copy_database(
            f"sqlite:///{source_path}", pg_urls["main"], verify=True, force=True
        )

    target = db.Database.from_url(pg_urls["main"]).connect()
    try:
        tables = dbcopy._ordered(dbcopy._tables(target), False)
        assert dbcopy.counts(target, tables) == before
        assert target.scalar("SELECT name FROM categories WHERE name='ReviewKeep'") == "ReviewKeep"
        assert target.scalar(
            "SELECT value FROM settings WHERE key='review_marker'"
        ) == "before"
    finally:
        target.close()


@PG_ONLY
def test_dbcopy_failed_verify_preserves_sequences(pg_urls, tmp_path, monkeypatch):
    def sequence_state(conn):
        names = [
            row[0] for row in conn.query(
                "SELECT sequencename FROM pg_sequences "
                "WHERE schemaname = current_schema() ORDER BY sequencename"
            )
        ]
        return {
            name: tuple(conn.query_one(
                "SELECT last_value, is_called FROM "
                f"{conn.dialect.quote_ident(name)}"
            ))
            for name in names
        }

    target = db.Database.from_url(pg_urls["main"]).connect()
    try:
        target.execute(
            "INSERT INTO settings(key, value) VALUES ('review_marker', 'before')"
        )
        target.commit()
        assert target.scalar("SELECT MAX(id) FROM categories") == 12
        sequences_before = sequence_state(target)
        assert sequences_before["categories_id_seq"] == (12, True)
    finally:
        target.close()

    source_path = tmp_path / "sequence-source.db"
    source = db.connect(source_path)
    try:
        db.migrate(source, backup=False)
        # The source's categories max is 1, so the old code would setval the
        # target sequence to 1 before verification rejects the copy.
        source.execute("DELETE FROM categories WHERE id <> 1")
        source.execute(
            "INSERT INTO settings(key, value) VALUES ('review_marker', 'after')"
        )
        source.commit()
        assert source.scalar("SELECT MAX(id) FROM categories") == 1
    finally:
        source.close()

    # Force a content mismatch: the copy itself would faithfully reproduce the
    # source, so a real checksum difference is not otherwise reachable here.
    real_checksum = dbcopy.checksum

    def mismatch(conn, tables):
        value = real_checksum(conn, tables)
        return "0" * 64 if conn.dialect.name == "postgresql" else value

    monkeypatch.setattr(dbcopy, "checksum", mismatch)
    with pytest.raises(db.DBError, match="verification failed"):
        dbcopy.copy_database(
            f"sqlite:///{source_path}", pg_urls["main"], verify=True, force=True
        )

    target = db.Database.from_url(pg_urls["main"]).connect()
    try:
        assert target.scalar("SELECT COUNT(*) FROM categories") == 12
        assert target.scalar(
            "SELECT value FROM settings WHERE key='review_marker'"
        ) == "before"
        # setval() is not transactional: a failed verification must leave every
        # target sequence exactly where it was.
        assert sequence_state(target) == sequences_before
        # The next normal insert must not collide with a restored row.
        new_id = target.insert(
            "categories", {"name": "After failed copy", "color": "#123456"}
        )
        assert new_id == 13
        target.rollback()
    finally:
        target.close()


@PG_ONLY
def test_dbcopy_stale_source_is_migrated_or_refused(pg_urls, tmp_path):
    source_path = tmp_path / "v7.db"
    source = db.connect(source_path)
    try:
        # v7 has the same columns as v8; only the v8 data migration (the Hotel
        # category) is missing.  A plain copy would pass --verify yet silently
        # produce a "v8" target without the v8 data effects.
        _apply(source, db.MIGRATIONS[:7])
        source.execute("INSERT INTO categories(id, name, color) VALUES (1, 'Food', '#111111')")
        source.commit()
        assert db.migration_status(source, db.MAIN_MIGRATIONS)["current_version"] == 7
    finally:
        source.close()

    try:
        dbcopy.copy_database(
            f"sqlite:///{source_path}", pg_urls["main"], verify=True, force=True
        )
    except db.DBError:
        # Refusing a stale source with a clear error is acceptable.
        return

    target = db.Database.from_url(pg_urls["main"]).connect()
    try:
        # Migrating the snapshot before copying is the preferred fix.
        assert target.scalar(
            "SELECT COUNT(*) FROM categories WHERE name='Hotel'"
        ) == 1
        assert db.migration_status(
            target, db.effective_main_migrations(target)
        )["complete"] is True
    finally:
        target.close()
