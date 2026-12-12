"""PostgreSQL backend, migration safety and SQLite→PostgreSQL copy tests.

These run when ``TEST_DATABASE_URL`` points at a disposable PostgreSQL server
(the SQLite suite is used otherwise).  Each test receives private databases
from the harness in ``conftest.py``.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from app import audit, db, dbcopy, gas
from app.db.migrations import Migration
from app.db.pg_migrations import PG_FUEL_BASELINE, PG_MAIN_BASELINE

pytestmark = pytest.mark.skipif(
    os.environ.get("EXPENSES_TEST_POSTGRESQL") != "1",
    reason="set TEST_DATABASE_URL (or DATABASE_URL) to run PostgreSQL tests",
)


def _fresh_database(url: str):
    conn = db.Database.from_url(url).connect()
    conn.execute("DROP SCHEMA public CASCADE")
    conn.execute("CREATE SCHEMA public")
    conn.commit()
    conn.close()
    return db.Database.from_url(url).connect()


def _backup_listing(path: Path) -> str:
    result = subprocess.run(
        ["pg_restore", "--list", str(path)], capture_output=True, text=True, check=True
    )
    return result.stdout


def test_pg_fresh_main_and_fuel_baselines_converge(pg_urls):
    main = _fresh_database(pg_urls["main"])
    try:
        result = db.migrate(main, backup=False)
        assert result.fresh is True
        assert result.applied == [8, *range(9, len(db.MIGRATIONS) + 1)]
        assert result.to_version == len(db.MIGRATIONS)
        status = db.migration_status(main, db.effective_main_migrations(main))
        assert status["backend"] == "postgresql"
        assert status["complete"] is True and status["current_version"] == len(db.MIGRATIONS)
        assert main.scalar(
            "SELECT COUNT(*) FROM information_schema.columns "
            "WHERE table_name='expenses' AND column_name='deleted_at'"
        ) == 1
        assert main.scalar(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name='audit_log'"
        ) == 1
        assert main.scalar(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name='expense_id_seq'"
        ) == 1
        assert main.scalar("SELECT COUNT(*) FROM categories") > 5
        assert main.scalar(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name='expenses' AND column_name='amount_chf'"
        ) == "double precision"
        assert main.scalar(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name='expenses' AND column_name='date'"
        ) == "text"
    finally:
        main.close()

    fuel = _fresh_database(pg_urls["fuel"])
    try:
        result = gas.migrate(fuel)
        assert result.fresh is True
        assert result.applied == [2, *range(3, len(gas.SCHEMA) + 1)]
        status = db.migration_status(fuel, gas.effective_fuel_migrations(fuel))
        assert status["complete"] is True and status["current_version"] == len(gas.SCHEMA)
        assert "level_after" in {
            r[0] for r in fuel.query(
                "SELECT column_name FROM information_schema.columns WHERE table_name='fillups'"
            )
        }
    finally:
        fuel.close()


def test_pg_v8_to_v9_preserves_realistic_expense_and_client_id(pg_urls, tmp_path):
    conn = _fresh_database(pg_urls["main"])
    try:
        db.upgrade(conn, [PG_MAIN_BASELINE], backup=False)
        category = conn.insert("categories", {"name": "Food", "color": "#112233"})
        method = conn.insert("payment_methods", {"name": "Everyday card"})
        trip = conn.insert("trips", {"name": "Rome 09/2026", "country": "IT"})
        expense_id = conn.insert("expenses", {
            "name": "Trattoria",
            "amount": 42.5,
            "currency": "CHF",
            "date": "2026-09-12",
            "fx_chf_eur": 1.07,
            "amount_chf": 42.5,
            "amount_eur": 39.72,
            "category_id": category,
            "payment_method_id": method,
            "trip_id": trip,
            "home_trip": 0,
            "country": "IT",
            "client_id": "offline-pg-v8",
            "created_at": "2020-01-02T03:04:05",
            "updated_at": "2020-01-02T03:04:05",
        })
        conn.execute(
            "INSERT INTO daily_allocation(expense_id, day, amount_chf, amount_eur) "
            "VALUES (?, '2026-09-12', 42.5, 39.72)",
            (expense_id,),
        )
        conn.execute("INSERT INTO settings(key, value) VALUES ('custom', 'kept')")
        conn.commit()

        from app import stats

        # The current stats layer needs deleted_at, so capture the v8 totals
        # with raw SQL before the upgrade and compare them with the v9 API.
        before_paid = conn.scalar(
            "SELECT SUM(amount_chf) FROM expenses WHERE date LIKE '2026-09-%'"
        )
        before_spread = conn.scalar(
            "SELECT SUM(amount_chf) FROM daily_allocation WHERE day LIKE '2026-09-%'"
        )
        result = db.upgrade(
            conn, db.effective_main_migrations(conn), backup_dir=tmp_path / "backups"
        )
        assert result.from_version == 8
        assert result.applied == list(range(9, len(db.MIGRATIONS) + 1))
        assert result.to_version == len(db.MIGRATIONS)
        assert result.backup_path is not None and result.backup_path.exists()
        listing = _backup_listing(result.backup_path)
        assert "expenses" in listing
        assert "audit_log" not in listing  # the backup is the pre-v9 safety copy
        assert "expense_id_seq" not in listing
        row = conn.execute(
            "SELECT name, amount_chf, client_id, created_at, deleted_at FROM expenses WHERE id=?",
            (expense_id,),
        ).fetchone()
        assert tuple(row) == (
            "Trattoria", 42.5, "offline-pg-v8", "2020-01-02T03:04:05", None,
        )
        assert conn.scalar("SELECT COUNT(*) FROM daily_allocation") == 1
        assert conn.scalar("SELECT value FROM settings WHERE key='custom'") == "kept"
        assert conn.scalar("SELECT COUNT(*) FROM audit_log") == 0
        # v9 only adds metadata: existing totals are exactly what they were on v8.
        assert before_paid == before_spread == 42.5
        assert stats.overview(conn, "paid", "2026-09", "2026-09")["total"][0] == before_paid
        assert stats.overview(conn, "spread", "2026-09", "2026-09")["total"][0] == before_spread
        status = db.migration_status(conn, db.effective_main_migrations(conn))
        assert status["complete"] is True and status["current_version"] == len(db.MIGRATIONS)
    finally:
        conn.close()


def test_pg_premigration_backup_and_failed_migration_rollback(pg_urls, tmp_path):
    conn = _fresh_database(pg_urls["main"])
    try:
        db.upgrade(conn, [PG_MAIN_BASELINE], backup=False)
        conn.execute("INSERT INTO categories(name, color) VALUES ('Keep', '#123456')")
        conn.commit()
        backup_dir = tmp_path / "backups"
        result = db.upgrade(
            conn,
            [PG_MAIN_BASELINE, Migration(9, "v9", "CREATE TABLE future_v9(id INTEGER);")],
            backup_dir=backup_dir,
        )
        assert result.applied == [9]
        assert result.backup_path is not None
        assert result.backup_path.suffix == ".dump"
        listing = _backup_listing(result.backup_path)
        assert "TABLE" in listing and "categories" in listing
        assert db.verify_backup(conn, result.backup_path) == {}
    finally:
        conn.close()

    # A failing migration rolls back completely and leaves the old schema usable.
    conn = _fresh_database(pg_urls["main"])
    try:
        db.upgrade(conn, [PG_MAIN_BASELINE], backup=False)
        conn.execute("INSERT INTO categories(name, color) VALUES ('Keep', '#123456')")
        conn.commit()
        bad = [
            PG_MAIN_BASELINE,
            Migration(9, "broken", "CREATE TABLE half_way(x); INSERT INTO no_such_table VALUES (1);"),
        ]
        with pytest.raises(db.MigrationError):
            db.upgrade(conn, bad, backup_dir=tmp_path / "backups")
        assert conn.scalar("SELECT name FROM categories WHERE name='Keep'") == "Keep"
        assert conn.scalar(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name='half_way'"
        ) == 0
        status = db.migration_status(conn, [PG_MAIN_BASELINE])
        assert status["current_version"] == 8 and status["complete"] is True
        conn.execute("INSERT INTO categories(name, color) VALUES ('After failure', '#000000')")
        conn.commit()
        backups = list((tmp_path / "backups").glob("expenses-premigrate-v8-*.dump"))
        assert backups  # the pre-migration backup is kept after a failure
    finally:
        conn.close()


def test_pg_backup_failure_refuses_to_migrate(pg_urls, tmp_path, monkeypatch):
    conn = _fresh_database(pg_urls["main"])
    try:
        db.upgrade(conn, [PG_MAIN_BASELINE], backup=False)
        conn.execute("INSERT INTO categories(name, color) VALUES ('Keep', '#123456')")
        conn.commit()

        def fail_backup(destination):
            raise db.BackupError("simulated pg_dump failure")

        monkeypatch.setattr(conn, "backup", fail_backup)
        with pytest.raises(db.BackupError, match="simulated"):
            db.upgrade(
                conn,
                [PG_MAIN_BASELINE, Migration(9, "v9", "CREATE TABLE should_not_exist(id);")],
                backup_dir=tmp_path / "backups",
            )
        assert conn.scalar(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name='should_not_exist'"
        ) == 0
        assert conn.scalar("SELECT name FROM categories WHERE name='Keep'") == "Keep"
    finally:
        conn.close()


def test_pg_refuses_newer_schema(pg_urls):
    conn = _fresh_database(pg_urls["main"])
    try:
        db.upgrade(conn, [PG_MAIN_BASELINE], backup=False)
        conn.execute(
            "INSERT INTO schema_migrations(version, name, backend, checksum, applied_at) "
            "VALUES (99, 'future', 'postgresql', 'x', '2026-01-01T00:00:00')"
        )
        conn.commit()
        with pytest.raises(db.SchemaTooNewError, match="v99"):
            db.upgrade(conn, [PG_MAIN_BASELINE])
        assert conn.scalar("SELECT COUNT(*) FROM schema_migrations WHERE version=99") == 1
    finally:
        conn.close()


def test_dbcopy_main_and_fuel_verify(pg_urls, tmp_path, monkeypatch):
    # Realistic v8 source: imports, allocations, FX, client ids, settings and
    # a goal/statement/income row, so the copy covers more than an empty schema.
    source_path = tmp_path / "source.db"
    source = db.connect(source_path)
    db.migrate(source)
    from app.importer import import_csv

    fixture = Path(__file__).parent / "fixtures" / "sept2026.csv"
    rep = import_csv(source, fixture.read_bytes(), mode="replace", dry_run=False)
    assert not rep.errors
    import_audit_count = source.scalar("SELECT COUNT(*) FROM audit_log")
    assert import_audit_count == rep.imported
    cat = source.scalar("SELECT id FROM categories WHERE name='Groceries'")
    pm = source.scalar("SELECT id FROM payment_methods WHERE name='Card A'")
    source.execute(
        "INSERT INTO goals(name, target, currency) VALUES ('House', 10000, 'CHF')"
    )
    goal = source.scalar("SELECT id FROM goals WHERE name='House'")
    source.execute(
        "INSERT INTO goal_contributions(goal_id, date, amount) VALUES (?, '2026-09-01', 250)",
        (goal,),
    )
    source.execute(
        "INSERT INTO statements(payment_method_id, period, amount) VALUES (?, '2026-09', 12)",
        (pm,),
    )
    source.execute(
        "INSERT INTO income(name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur) "
        "VALUES ('Salary', 5000, 'CHF', '2026-09-25', 1.07, 5000, 4672.90)"
    )
    source.execute(
        "UPDATE expenses SET client_id='offline-client-1' WHERE id = "
        "(SELECT MIN(id) FROM expenses)"
    )
    # One live audit entry and one trashed expense: dbcopy --verify must cover
    # both the new table and the new column, including offline client ids.
    trashed_id = source.scalar("SELECT MAX(id) FROM expenses")
    source.execute(
        "UPDATE expenses SET client_id='offline-trashed-1' WHERE id=?", (trashed_id,)
    )
    audit.record_expense(
        source, "create", None, audit.expense_snapshot(source, trashed_id)
    )
    old = audit.expense_snapshot(source, trashed_id)
    deleted_at = "2026-09-30T12:00:00"
    source.execute("UPDATE expenses SET deleted_at=? WHERE id=?", (deleted_at, trashed_id))
    source.execute("DELETE FROM daily_allocation WHERE expense_id=?", (trashed_id,))
    audit.record_expense(
        source, "delete", old, audit.expense_snapshot(source, trashed_id)
    )
    source.execute("INSERT INTO settings(key, value) VALUES ('custom', 'kept')")
    source.commit()
    original = {
        "expense_id": source.scalar("SELECT MIN(id) FROM expenses"),
        "created_at": source.scalar(
            "SELECT created_at FROM expenses WHERE id=(SELECT MIN(id) FROM expenses)"
        ),
        "client_id": source.scalar(
            "SELECT client_id FROM expenses WHERE id=(SELECT MIN(id) FROM expenses)"
        ),
        "trashed_id": trashed_id,
        "deleted_at": deleted_at,
    }
    source.close()

    report = dbcopy.copy_database(
        f"sqlite:///{source_path}", pg_urls["main"], verify=True, force=True
    )
    assert report["kind"] == "main"
    assert report["verified"] is True
    assert report["source_counts"] == report["target_counts"]
    assert report["source_counts"]["expenses"] == 49
    assert report["source_counts"]["daily_allocation"] > 0
    assert report["source_counts"]["fx_rates"] > 0
    assert report["source_counts"]["audit_log"] == import_audit_count + 2
    assert "audit_log" in report["tables"]

    target = db.Database.from_url(pg_urls["main"]).connect()
    try:
        assert target.scalar(
            "SELECT client_id FROM expenses WHERE id=?", (original["expense_id"],)
        ) == original["client_id"]
        assert target.scalar(
            "SELECT created_at FROM expenses WHERE id=?", (original["expense_id"],)
        ) == original["created_at"]
        assert target.scalar("SELECT value FROM settings WHERE key='custom'") == "kept"
        assert target.scalar(
            "SELECT deleted_at FROM expenses WHERE id=?", (original["trashed_id"],)
        ) == original["deleted_at"]
        assert target.scalar(
            "SELECT client_id FROM expenses WHERE id=?", (original["trashed_id"],)
        ) == "offline-trashed-1"
        assert target.scalar("SELECT COUNT(*) FROM audit_log") == import_audit_count + 2
        assert target.scalar(
            "SELECT COUNT(*) FROM audit_log WHERE entity_id=? AND action='delete' "
            "AND old_json LIKE '%offline-trashed-1%' AND new_json LIKE '%deleted_at%'",
            (original["trashed_id"],),
        ) == 1
        # Sequence reset: new rows must not collide with copied explicit ids.
        new_id = target.insert("categories", {
            "name": "After copy", "color": "#000000", "essential": 0,
            "is_travel": 0, "is_rent": 0, "sort": 99,
        })
        assert new_id > target.scalar("SELECT MAX(id) FROM categories") - 1
        max_audit = target.scalar("SELECT MAX(id) FROM audit_log")
        new_audit_id = target.insert("audit_log", {
            "entity_type": "expense",
            "entity_id": original["expense_id"],
            "action": "update",
            "old_json": "{}",
            "new_json": "{}",
        })
        assert new_audit_id > max_audit
        target.rollback()
    finally:
        target.close()

    # Fuel copy uses the same explicit-id/sequence path.
    gas_path = tmp_path / "gas.db"
    fuel = gas.connect(gas_path)
    gas.migrate(fuel)
    fuel.execute(
        "INSERT INTO fillups(date, odometer, liters, price_per_liter, total_price, "
        "currency, full_tank, fx_chf_eur, total_chf, total_eur) VALUES "
        "('2026-01-01', 1000, 40, 1.8, 72, 'CHF', 1, 1.07, 72, 67.29)"
    )
    fuel.execute("INSERT INTO settings(key, value) VALUES ('tank_liters', '45')")
    fuel.commit()
    fuel.close()
    gas_report = dbcopy.copy_database(
        f"sqlite:///{gas_path}", pg_urls["fuel"], verify=True, force=True
    )
    assert gas_report["kind"] == "fuel" and gas_report["verified"] is True
    fuel_target = db.Database.from_url(pg_urls["fuel"]).connect()
    try:
        assert fuel_target.scalar("SELECT value FROM settings WHERE key='tank_liters'") == "45"
        assert fuel_target.insert("fillups", {
            "date": "2026-02-01", "odometer": 1500, "liters": 30,
            "price_per_liter": 2.0, "total_price": 60, "currency": "CHF",
            "full_tank": 1, "fx_chf_eur": 1.07, "total_chf": 60, "total_eur": 56.07,
        }) > 1
        fuel_target.rollback()
    finally:
        fuel_target.close()

    # Serve the application from the copied databases: readiness, login, the
    # imported main data and the independent fuel database all use the copies.
    from app.config import get_settings
    monkeypatch.setenv("DATABASE_URL", pg_urls["main"])
    monkeypatch.setenv("FUEL_DATABASE_URL", pg_urls["fuel"])
    get_settings.cache_clear()
    from fastapi.testclient import TestClient
    from app.main import app
    try:
        with TestClient(app) as client:
            assert client.get("/api/ready").status_code == 200
            client.headers.update({"X-App": "1"})
            assert client.post(
                "/api/auth/login", json={"password": "test-password"}
            ).status_code == 200
            meta = client.get("/api/meta").json()
            assert any(c["name"] == "Groceries" for c in meta["categories"])
            assert client.get("/api/expenses", params={"limit": 5}).status_code == 200
            gas_payload = client.get("/api/gas").json()
            assert gas_payload["summary"]["fillups"] == 1
    finally:
        get_settings.cache_clear()


def test_dbcopy_dry_run_and_checksum_mismatch(pg_urls, tmp_path):
    source_path = tmp_path / "source.db"
    source = db.connect(source_path)
    db.migrate(source)
    source.close()
    before = db.Database.from_url(pg_urls["main"]).connect()
    try:
        before_count = before.scalar("SELECT COUNT(*) FROM categories")
        report = dbcopy.copy_database(
            f"sqlite:///{source_path}", pg_urls["main"], dry_run=True
        )
        assert report["dry_run"] is True
        assert before.scalar("SELECT COUNT(*) FROM categories") == before_count
    finally:
        before.close()

    # Verification is content-based, not just a row count.
    source = db.connect(source_path)
    target = db.Database.from_url(pg_urls["main"]).connect()
    try:
        target.execute("UPDATE categories SET color='#000000' WHERE name='Groceries'")
        target.commit()
        tables = dbcopy._ordered(dbcopy._tables(target), False)
        assert dbcopy.checksum(source, tables) != dbcopy.checksum(target, tables)
    finally:
        source.close()
        target.close()


def test_sqlite_and_pg_migration_history_have_same_logical_version(pg_urls, tmp_path):
    sqlite = db.connect(tmp_path / "logical.db")
    try:
        db.migrate(sqlite)
        sqlite_status = db.migration_status(sqlite, db.effective_main_migrations(sqlite))
    finally:
        sqlite.close()
    pg = db.Database.from_url(pg_urls["main"]).connect()
    try:
        pg_status = db.migration_status(pg, db.effective_main_migrations(pg))
    finally:
        pg.close()
    assert sqlite_status["current_version"] == pg_status["current_version"] == len(db.MIGRATIONS)
    assert sqlite_status["complete"] and pg_status["complete"]
