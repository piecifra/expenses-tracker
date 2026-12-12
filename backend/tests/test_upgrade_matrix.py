"""Upgrade matrix with realistic owner data (SQLite v1→v9, fuel v1→v2)."""
from __future__ import annotations

import sqlite3

from app import db, gas


def _apply(conn, scripts):
    for version, sql in enumerate(scripts, start=1):
        conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")


def test_owner_main_v1_to_v9_preserves_data_and_history(tmp_path):
    conn = db.connect(tmp_path / "owner-v1.db")
    try:
        _apply(conn, db.MIGRATIONS[:1])
        conn.execute("INSERT INTO categories(id, name, color) VALUES (1, 'Food', '#111111')")
        conn.execute("INSERT INTO cards(id, name) VALUES (1, 'Old card')")
        conn.execute(
            "INSERT INTO payment_methods(id, name, card_id, reviewed, sort) "
            "VALUES (1, 'Card A', 1, 1, 0)"
        )
        conn.execute("INSERT INTO trips(id, name) VALUES (1, 'Hometown 08/2026')")
        conn.execute(
            "INSERT INTO expenses(id, name, amount, currency, date, fx_chf_eur, "
            "amount_chf, amount_eur, category_id, trip_id, in_italy, client_id, "
            "created_at, updated_at) VALUES "
            "(42, 'Pizza', 20, 'CHF', '2026-08-01', 1.07, 20, 18.69, 1, 1, 1, "
            "'offline-42', '2020-01-02T03:04:05', '2020-01-02T03:04:05')"
        )
        conn.execute(
            "INSERT INTO daily_allocation(expense_id, day, amount_chf, amount_eur) "
            "VALUES (42, '2026-08-01', 20, 18.69)"
        )
        conn.execute("INSERT INTO fx_rates(date, chf_eur, source) VALUES ('2026-08-01', 1.07, 'test')")
        conn.execute("INSERT INTO settings(key, value) VALUES ('custom', 'kept')")
        conn.commit()

        result = db.migrate(conn, backup_dir=tmp_path / "backups")
        assert result.from_version == 1
        assert result.applied == list(range(2, len(db.MIGRATIONS) + 1))
        assert result.backup_path is not None and result.backup_path.exists()
        assert conn.scalar("PRAGMA user_version") == len(db.MIGRATIONS)
        assert conn.scalar("SELECT COUNT(*) FROM expenses") == 1
        assert conn.scalar("SELECT deleted_at FROM expenses WHERE id=42") is None
        assert conn.scalar(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='audit_log'"
        ) == 1
        row = conn.execute(
            "SELECT id, client_id, created_at, home_trip, country FROM expenses"
        ).fetchone()
        assert tuple(row) == (42, "offline-42", "2020-01-02T03:04:05", 1, "IT")
        assert conn.scalar("SELECT COUNT(*) FROM daily_allocation") == 1
        assert conn.scalar("SELECT value FROM settings WHERE key='custom'") == "kept"
        assert conn.scalar("SELECT chf_eur FROM fx_rates WHERE date='2026-08-01'") == 1.07
        history = [r[0] for r in conn.query("SELECT version FROM schema_migrations ORDER BY version")]
        assert history == list(range(1, len(db.MIGRATIONS) + 1))
        backup = sqlite3.connect(result.backup_path)
        try:
            assert backup.execute("PRAGMA user_version").fetchone()[0] == 1
            assert backup.execute("SELECT client_id FROM expenses").fetchone()[0] == "offline-42"
        finally:
            backup.close()
    finally:
        conn.close()


def test_fuel_v1_to_v2_preserves_fillups_and_settings(tmp_path):
    conn = gas.connect(tmp_path / "owner-gas-v1.db")
    try:
        _apply(conn, gas.SCHEMA[:1])
        conn.execute(
            "INSERT INTO fillups(id, date, odometer, liters, price_per_liter, total_price, "
            "currency, full_tank, fx_chf_eur, total_chf, total_eur, notes, created_at) VALUES "
            "(7, '2026-08-01', 12345, 40, 1.8, 72, 'CHF', 1, 1.07, 72, 67.29, "
            "'keep me', '2020-01-02T03:04:05')"
        )
        conn.execute("INSERT INTO settings(key, value) VALUES ('tank_liters', '45')")
        conn.commit()
        result = gas.migrate(conn)
        assert result.from_version == 1
        assert result.applied == list(range(2, len(gas.SCHEMA) + 1))
        assert result.backup_path is not None and result.backup_path.exists()
        row = conn.execute(
            "SELECT id, notes, created_at, level_after FROM fillups"
        ).fetchone()
        assert tuple(row) == (7, "keep me", "2020-01-02T03:04:05", None)
        assert conn.scalar("SELECT value FROM settings WHERE key='tank_liters'") == "45"
        assert [r[0] for r in conn.query(
            "SELECT version FROM schema_migrations ORDER BY version"
        )] == list(range(1, len(gas.SCHEMA) + 1))
    finally:
        conn.close()