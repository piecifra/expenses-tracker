"""Versioned migration history, baseline, verified backup and rollback safety."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app import db, gas
from app.db.migrations import Migration


def _apply(conn, scripts):
    for version, sql in enumerate(scripts, start=1):
        conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")


def _history(conn):
    return [dict(r) for r in conn.query(
        "SELECT version, name, backend, checksum, applied_at FROM schema_migrations ORDER BY version"
    )]


def _logical_schema(conn):
    return [tuple(r) for r in conn.query(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' AND name != 'schema_migrations' ORDER BY type, name"
    )]


def test_fresh_database_records_history_and_reruns_are_noops(tmp_path):
    conn = db.connect(tmp_path / "fresh.db")
    try:
        result = db.migrate(conn)
        assert result.fresh is True
        assert result.applied == list(range(1, len(db.MIGRATIONS) + 1))
        assert result.backup_path is None          # nothing to back up yet
        assert conn.scalar("PRAGMA user_version") == len(db.MIGRATIONS)

        history = _history(conn)
        assert [r["version"] for r in history] == list(range(1, len(db.MIGRATIONS) + 1))
        assert all(r["backend"] == "sqlite" for r in history)
        assert [r["checksum"] for r in history] == [
            db.migration_checksum(sql) for sql in db.MIGRATIONS
        ]
        assert conn.scalar("SELECT COUNT(*) FROM categories") > 5  # seeded once

        before = [r["applied_at"] for r in history]
        again = db.migrate(conn)
        assert again.fresh is False
        assert again.applied == [] and again.baselined == []
        assert again.changed is False
        assert [r["applied_at"] for r in _history(conn)] == before
        assert conn.scalar("SELECT COUNT(*) FROM categories") > 5
    finally:
        conn.close()


def test_existing_v8_is_baselined_without_rerunning_sql(tmp_path):
    conn = db.connect(tmp_path / "v8.db")
    try:
        _apply(conn, db.MIGRATIONS)
        conn.execute("INSERT INTO categories(name, color, sort) VALUES ('Mine', '#010203', 7)")
        conn.commit()
        result = db.migrate(conn, backup_dir=tmp_path / "backups")
        assert result.applied == []
        assert result.baselined == list(range(1, len(db.MIGRATIONS) + 1))
        assert result.backup_path is None          # schema is already current
        assert conn.scalar("SELECT color FROM categories WHERE name = 'Mine'") == "#010203"
        assert [r["version"] for r in _history(conn)] == list(range(1, len(db.MIGRATIONS) + 1))
    finally:
        conn.close()


@pytest.mark.parametrize("version", range(1, len(db.MIGRATIONS) + 1), ids=lambda v: f"v{v}")
def test_fresh_and_upgraded_schemas_match_for_every_prior_version(tmp_path, version):
    fresh = db.connect(tmp_path / "fresh.db")
    upgraded = db.connect(tmp_path / "upgraded.db")
    try:
        db.migrate(fresh)
        _apply(upgraded, db.MIGRATIONS[:version])
        upgraded.execute("INSERT INTO categories(name, color, sort) VALUES ('Mine', '#010203', 7)")
        upgraded.commit()
        db.migrate(upgraded, backup_dir=tmp_path / "backups")

        assert _logical_schema(fresh) == _logical_schema(upgraded)
        assert fresh.scalar("PRAGMA user_version") == upgraded.scalar("PRAGMA user_version")
        assert [
            (r["version"], r["name"], r["checksum"]) for r in _history(fresh)
        ] == [
            (r["version"], r["name"], r["checksum"]) for r in _history(upgraded)
        ]
    finally:
        fresh.close()
        upgraded.close()


def test_custom_migration_list_does_not_seed_main_defaults(tmp_path):
    conn = db.connect(tmp_path / "custom.db")
    try:
        custom = [Migration(1, "custom", "CREATE TABLE custom_only(id INTEGER);")]
        result = db.migrate(conn, custom)
        assert result.fresh is True
        assert result.applied == [1]
        assert conn.scalar("SELECT 1 FROM sqlite_master WHERE name = 'custom_only'") == 1
        assert conn.scalar("SELECT 1 FROM sqlite_master WHERE name = 'categories'") is None
        assert conn.scalar("SELECT 1 FROM sqlite_master WHERE name = 'payment_methods'") is None
    finally:
        conn.close()


def test_readiness_and_cli_use_effective_migration_lists(tmp_path, monkeypatch, capsys):
    from app import migrate as migrate_cli
    from app.config import get_settings

    for var in ("DATABASE_URL", "FUEL_DATABASE_URL", "DB_PATH", "GAS_DB_PATH"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "main.db"))
    monkeypatch.setenv("GAS_DB_PATH", str(tmp_path / "gas.db"))
    get_settings.cache_clear()
    try:
        monkeypatch.setattr(
            db, "MIGRATIONS", [*db.MIGRATIONS, "CREATE TABLE main_v9(id INTEGER);"]
        )
        monkeypatch.setattr(
            gas, "SCHEMA", [*gas.SCHEMA, "CREATE TABLE fuel_v3(id INTEGER);"]
        )

        main = db.connect(tmp_path / "main.db")
        try:
            assert db.migrate(main).applied[-1] == len(db.MIGRATIONS)
        finally:
            main.close()
        fuel = gas.connect(tmp_path / "gas.db")
        try:
            assert gas.migrate(fuel).applied[-1] == len(gas.SCHEMA)
        finally:
            fuel.close()

        readiness = db.check_readiness()
        assert readiness["ok"] is True
        assert readiness["checks"]["main"]["latest_version"] == len(db.MIGRATIONS)
        assert readiness["checks"]["fuel"]["latest_version"] == len(gas.SCHEMA)
        assert migrate_cli._print_status() == 0
        output = capsys.readouterr().out
        assert f'"latest_version": {len(db.MIGRATIONS)}' in output
        assert f'"latest_version": {len(gas.SCHEMA)}' in output
    finally:
        get_settings.cache_clear()


def test_sparse_baseline_version_is_complete_without_sqlite_history(tmp_path):
    """A backend may start at a single baseline (PostgreSQL main is v8)."""
    conn = db.connect(tmp_path / "sparse.db")
    try:
        conn.executescript("CREATE TABLE existing(id INTEGER); PRAGMA user_version = 8;")
        baseline = Migration(8, "baseline_v8", "CREATE TABLE must_not_run(id);")
        result = db.upgrade(conn, [baseline], name="expenses", backup=False)
        assert result.baselined == [8]
        assert result.applied == []
        assert conn.scalar("SELECT 1 FROM sqlite_master WHERE name = 'must_not_run'") is None

        status = db.migration_status(conn, [baseline])
        assert status["complete"] is True
        assert status["pending"] == []
        assert db.upgrade(conn, [baseline], name="expenses", backup=False).changed is False

        fresh = db.connect(tmp_path / "sparse-fresh.db")
        try:
            created = Migration(8, "baseline_v8", "CREATE TABLE baseline_v8(id);")
            fresh_result = db.upgrade(fresh, [created], name="expenses", backup=False)
            assert fresh_result.fresh is True
            assert fresh_result.from_version == 0
            assert fresh_result.applied == [8]
            assert fresh_result.to_version == 8
        finally:
            fresh.close()
    finally:
        conn.close()


def test_legacy_v1_can_use_a_migration_list_starting_after_v1(tmp_path):
    conn = db.connect(tmp_path / "legacy-sparse.db")
    try:
        _apply(conn, db.MIGRATIONS[:1])
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
        migration = Migration(2, "v2_only", "CREATE TABLE extra(id);")
        result = db.upgrade(
            conn, [migration], name="expenses", backup=False,
            legacy_v1=db.MAIN_LEGACY_V1,
        )
        assert result.baselined == []
        assert result.applied == [2]
        assert [r["version"] for r in _history(conn)] == [2]
        assert conn.scalar("PRAGMA user_version") == 2
    finally:
        conn.close()


def test_existing_v1_upgrade_has_verified_old_backup(tmp_path):
    path = tmp_path / "old.db"
    conn = db.connect(path)
    try:
        _apply(conn, db.MIGRATIONS[:1])
        conn.execute("INSERT INTO cards(name) VALUES ('Old card')")
        conn.commit()
        result = db.migrate(conn, backup_dir=tmp_path / "backups")
        assert result.baselined == [1]
        assert result.applied == list(range(2, len(db.MIGRATIONS) + 1))
        assert result.backup_path is not None
        assert result.backup_path.name.startswith("old-premigrate-v1-")

        backup = sqlite3.connect(result.backup_path)
        try:
            assert backup.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert backup.execute("PRAGMA user_version").fetchone()[0] == 1
            assert backup.execute("SELECT name FROM cards").fetchone()[0] == "Old card"
        finally:
            backup.close()
        assert conn.scalar("SELECT name FROM cards") == "Old card"
        assert [r["version"] for r in _history(conn)] == list(range(1, len(db.MIGRATIONS) + 1))
    finally:
        conn.close()


def test_true_pre_versioned_v1_status_and_upgrade_with_backup(tmp_path):
    path = tmp_path / "legacy.db"
    conn = db.connect(path)
    try:
        # A genuine pre-versioned v1 database: schema.sql only, user_version=0.
        conn.executescript(db.MIGRATIONS[0])
        conn.execute("INSERT INTO cards(name) VALUES ('Legacy card')")
        conn.commit()

        status = db.migration_status(
            conn, db.MAIN_MIGRATIONS, legacy_v1=db.MAIN_LEGACY_V1
        )
        assert status["legacy_v1"] is True
        assert status["current_version"] == 1
        assert status["pending"] == list(range(2, len(db.MIGRATIONS) + 1))
        assert status["complete"] is False

        result = db.migrate(conn, backup_dir=tmp_path / "backups")
        assert result.from_version == 1
        assert result.baselined == [1]
        assert result.applied == list(range(2, len(db.MIGRATIONS) + 1))
        assert result.backup_path is not None

        backup = sqlite3.connect(result.backup_path)
        try:
            # The backup preserves the original file exactly (user_version=0);
            # only the migration history interprets it as logical v1.
            assert backup.execute("PRAGMA user_version").fetchone()[0] == 0
            assert backup.execute("SELECT name FROM cards").fetchone()[0] == "Legacy card"
        finally:
            backup.close()
        assert conn.scalar("SELECT name FROM cards") == "Legacy card"
    finally:
        conn.close()


def test_wal_backup_contains_uncheckpointed_committed_data(tmp_path):
    path = tmp_path / "wal.db"
    conn = db.connect(path)
    try:
        assert conn.scalar("PRAGMA journal_mode") == "wal"
        _apply(conn, db.MIGRATIONS[:1])
        conn.execute("INSERT INTO cards(name) VALUES ('In WAL')")
        conn.commit()
        wal = Path(f"{path}-wal")
        assert wal.exists() and wal.stat().st_size > 0

        result = db.migrate(conn, backup_dir=tmp_path / "backups")
        assert result.backup_path is not None
        backup = sqlite3.connect(result.backup_path)
        try:
            assert backup.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert backup.execute("SELECT name FROM cards").fetchone()[0] == "In WAL"
        finally:
            backup.close()
    finally:
        conn.close()


def test_open_transaction_is_committed_into_verified_backup(tmp_path):
    conn = db.connect(tmp_path / "open-tx.db")
    try:
        _apply(conn, db.MIGRATIONS[:1])
        conn.execute("INSERT INTO cards(name) VALUES ('Pending at backup')")
        assert conn.in_transaction is True

        result = db.migrate(conn, backup_dir=tmp_path / "backups")
        assert result.backup_path is not None
        backup = sqlite3.connect(result.backup_path)
        try:
            assert backup.execute("SELECT name FROM cards").fetchone()[0] == "Pending at backup"
        finally:
            backup.close()
        assert conn.scalar("SELECT name FROM cards") == "Pending at backup"
    finally:
        conn.close()


def test_verified_backup_refuses_backend_without_implementation(tmp_path):
    class FakeConnection:
        dialect = type("Dialect", (), {"name": "mysql"})()
        in_transaction = False

        def backup(self, destination):
            raise AssertionError("must not be called")

    with pytest.raises(db.BackupError, match="not implemented"):
        db.create_verified_backup(FakeConnection(), tmp_path / "backups", "x", 8)
    assert not (tmp_path / "backups").exists()


def test_verify_backup_checks_integrity_and_row_counts(tmp_path):
    conn = db.connect(tmp_path / "verify.db")
    try:
        db.migrate(conn)
        backup = db.create_verified_backup(conn, tmp_path / "backups", "verify", 8)
        assert db.verify_backup(conn, backup)["categories"] > 5

        conn.execute("INSERT INTO categories(name, color) VALUES ('Extra', '#000000')")
        with pytest.raises(db.BackupError):
            db.verify_backup(conn, backup)

        broken = tmp_path / "broken.db"
        broken.write_bytes(b"not a sqlite database")
        with pytest.raises(db.BackupError):
            db.verify_backup(conn, broken)
    finally:
        conn.close()


def test_backup_failure_aborts_before_touching_database(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "old.db")
    try:
        _apply(conn, db.MIGRATIONS[:1])
        conn.execute("INSERT INTO cards(name) VALUES ('Keep')")
        conn.commit()

        def fail_verification(*args, **kwargs):
            raise db.BackupError("simulated verification failure")

        monkeypatch.setattr("app.db.migrations.verify_backup", fail_verification)
        with pytest.raises(db.BackupError):
            db.migrate(conn, backup_dir=tmp_path / "backups")
        assert conn.scalar("PRAGMA user_version") == 1
        assert conn.scalar("SELECT name FROM cards") == "Keep"
        assert not db.migrations.history_exists(conn)
        assert list((tmp_path / "backups").glob("*.db")) == []
    finally:
        conn.close()


def test_failed_migration_rolls_back_and_keeps_backup(tmp_path):
    conn = db.connect(tmp_path / "old.db")
    try:
        _apply(conn, db.MIGRATIONS[:1])
        conn.execute("INSERT INTO cards(name) VALUES ('Keep')")
        conn.commit()
        bad = [
            Migration(1, "schema", db.MIGRATIONS[0]),
            Migration(2, "broken", "CREATE TABLE half_way(x);\nINSERT INTO no_such_table VALUES (1);"),
        ]
        with pytest.raises(db.MigrationError):
            db.upgrade(conn, bad, name="expenses", backup_dir=tmp_path / "backups",
                       legacy_v1=db.MAIN_LEGACY_V1)
        assert conn.scalar("PRAGMA user_version") == 1
        assert conn.scalar("SELECT name FROM cards") == "Keep"
        assert conn.scalar("SELECT 1 FROM sqlite_master WHERE name = 'half_way'") is None
        assert [r["version"] for r in _history(conn)] == [1]
        backups = list((tmp_path / "backups").glob("old-premigrate-v1-*.db"))
        assert len(backups) == 1
    finally:
        conn.close()


def test_failed_first_migration_leaves_no_bookkeeping(tmp_path):
    conn = db.connect(tmp_path / "fresh.db")
    try:
        bad = [Migration(1, "broken", "CREATE TABLE half_way(x);\nINSERT INTO no_such_table VALUES (1);")]
        with pytest.raises(db.MigrationError):
            db.upgrade(conn, bad, name="expenses")
        assert conn.scalar("PRAGMA user_version") == 0
        assert conn.scalar("SELECT 1 FROM sqlite_master WHERE name = 'half_way'") is None
        assert not db.migrations.history_exists(conn)
    finally:
        conn.close()


def test_refuses_newer_user_version_and_history(tmp_path):
    path = tmp_path / "newer.db"
    conn = db.connect(path)
    try:
        conn.executescript("CREATE TABLE future_data(id);\nPRAGMA user_version = 99;")
        with pytest.raises(db.SchemaTooNewError) as exc:
            db.migrate(conn)
        assert "v99" in str(exc.value) and "Refusing to start" in str(exc.value)
        assert conn.scalar("SELECT COUNT(*) FROM future_data") == 0
        assert conn.scalar("PRAGMA user_version") == 99
    finally:
        conn.close()

    conn = db.connect(tmp_path / "newer-history.db")
    try:
        db.migrate(conn)
        conn.execute(
            "INSERT INTO schema_migrations(version, name, backend, checksum, applied_at) "
            "VALUES (99, 'future', 'sqlite', 'x', '2026-01-01T00:00:00')"
        )
        conn.commit()
        with pytest.raises(db.SchemaTooNewError):
            db.migrate(conn)
        assert conn.scalar("SELECT COUNT(*) FROM schema_migrations") == len(db.MIGRATIONS) + 1
    finally:
        conn.close()


def test_checksum_tampering_is_reported_and_refused(tmp_path):
    conn = db.connect(tmp_path / "tampered.db")
    try:
        db.migrate(conn)
        conn.execute("UPDATE schema_migrations SET checksum = 'tampered' WHERE version = 2")
        conn.commit()

        status = db.migration_status(conn, db.MAIN_MIGRATIONS)
        assert status["complete"] is False
        assert status["checksum_mismatches"] == [2]
        with pytest.raises(db.MigrationError, match="checksum"):
            db.migrate(conn)
    finally:
        conn.close()


def test_refuses_unrecognised_version_zero_tables(tmp_path):
    conn = db.connect(tmp_path / "mystery.db")
    try:
        conn.execute("CREATE TABLE mystery(id INTEGER)")
        with pytest.raises(db.MigrationError):
            db.migrate(conn)
        assert conn.scalar("SELECT 1 FROM sqlite_master WHERE name = 'mystery'") == 1
        assert not db.migrations.history_exists(conn)
    finally:
        conn.close()


def test_fuel_baseline_and_migration_history(tmp_path):
    conn = gas.connect(tmp_path / "gas.db")
    try:
        _apply(conn, gas.SCHEMA[:1])
        conn.execute(
            "INSERT INTO fillups(date, odometer, liters, price_per_liter, total_price, currency,"
            " full_tank, fx_chf_eur, total_chf, total_eur) VALUES"
            " ('2026-09-01', 1000, 40, 1.8, 72, 'CHF', 1, 1.07, 72, 67.29)"
        )
        conn.commit()
        result = gas.migrate(conn)
        assert result.baselined == [1]
        assert result.applied == list(range(2, len(gas.SCHEMA) + 1))
        assert conn.scalar("PRAGMA user_version") == len(gas.SCHEMA)
        assert conn.scalar("SELECT COUNT(*) FROM fillups") == 1
        assert "level_after" in {r[1] for r in conn.query("PRAGMA table_info(fillups)")}
        assert [r["version"] for r in _history(conn)] == list(range(1, len(gas.SCHEMA) + 1))
        assert conn.scalar("SELECT name FROM schema_migrations WHERE version = 2") == "gas_schema_v2"
    finally:
        conn.close()


def test_nightly_prune_never_deletes_premigration_backups(tmp_path):
    from app.tasks import prune

    names = [
        "expenses-2026-01-01_0300.db",
        "expenses-2026-01-02_0300.db",
        "expenses-premigrate-v1-20260101_030000.db",
        "expenses-premigrate-v7-20260102_030000.db",
    ]
    for name in names:
        (tmp_path / name).write_bytes(b"x")
    prune(tmp_path, keep=1, which="expenses")
    remaining = {p.name for p in tmp_path.glob("*.db")}
    assert names[0] not in remaining
    assert names[1] in remaining
    assert names[2] in remaining and names[3] in remaining
