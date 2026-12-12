"""The thin DB-API surface: rows, ids, transactions, dialect and env helpers."""
from __future__ import annotations

import re

import pytest

from app import db
from app.config import get_settings
from app.version import get_version


def test_row_access_insert_and_transaction(tmp_path):
    conn = db.connect(tmp_path / "abstraction.db")
    try:
        db.migrate(conn)
        new_id = conn.insert("categories", {
            "name": "Test category", "color": "#123456", "essential": 0,
            "is_travel": 0, "is_rent": 0, "sort": 99,
        })
        assert isinstance(new_id, int) and new_id > 0

        row = conn.execute(
            "SELECT id, name, color FROM categories WHERE id = ?", (new_id,)
        ).fetchone()
        assert row[0] == new_id
        assert row["name"] == "Test category"
        assert row["NAME"] == "Test category"          # SQLite-like case folding
        assert row.get("missing", "fallback") == "fallback"
        assert row.keys() == ["id", "name", "color"]
        assert tuple(row) == (new_id, "Test category", "#123456")
        assert dict(row) == {"id": new_id, "name": "Test category", "color": "#123456"}
        assert dict(conn.execute(
            "SELECT name, id FROM categories WHERE id = ?", (new_id,)
        )) == {"Test category": new_id}

        cur = conn.execute("UPDATE categories SET color = ? WHERE id = ?", ("#654321", new_id))
        assert cur.rowcount == 1
        assert conn.scalar("SELECT color FROM categories WHERE id = ?", (new_id,)) == "#654321"

        with pytest.raises(RuntimeError):
            with conn.transaction():
                conn.execute("INSERT INTO cards(name) VALUES ('rolled back')")
                raise RuntimeError("abort")
        assert conn.scalar("SELECT COUNT(*) FROM cards WHERE name = 'rolled back'") == 0

        # Like sqlite3, the connection context manager commits but does not close.
        with conn:
            conn.execute("INSERT INTO cards(name) VALUES ('committed')")
        assert conn.scalar("SELECT COUNT(*) FROM cards WHERE name = 'committed'") == 1
    finally:
        conn.close()


def test_dialect_upsert_placeholders_and_timestamps():
    assert db.qmark_to_format(
        "SELECT * FROM t WHERE a = ? AND b = '?' AND c = \"?\" -- ?\n AND d = ?"
    ) == "SELECT * FROM t WHERE a = %s AND b = '?' AND c = \"?\" -- ?\n AND d = %s"

    conn = db.connect(":memory:")
    try:
        conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
        upsert = db.insert_sql("settings", ["key", "value"], ["key"], update_columns=["value"])
        conn.execute(upsert, ("theme", "dark"))
        conn.execute(upsert, ("theme", "light"))
        assert conn.scalar("SELECT value FROM settings WHERE key = 'theme'") == "light"
        ignore = conn.dialect.upsert("settings", ["key", "value"], ["key"], ignore=True)
        conn.execute(ignore, ("theme", "ignored"))
        assert conn.scalar("SELECT value FROM settings WHERE key = 'theme'") == "light"
        assert conn.dialect.like("name") == "LOWER(name) LIKE LOWER(?)"
    finally:
        conn.close()

    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", db.now_iso())
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}", db.now_iso_ms())


def test_url_helpers_and_redaction():
    assert db.sqlite_url_for_path("/data/expenses.db") == "sqlite:////data/expenses.db"
    assert db.sqlite_path_from_url("sqlite:////data/expenses.db") == "/data/expenses.db"
    assert db.sqlite_path_from_url("sqlite:///relative.db") == "relative.db"
    assert db.sqlite_path_from_url("sqlite:///:memory:") == ":memory:"
    assert db.is_sqlite_url("sqlite:///x.db")

    url = "postgresql://alice:secret@db.example:5432/expenses?sslmode=require"
    assert db.redact_url(url) == "postgresql://alice:***@db.example:5432/expenses?sslmode=require"
    assert "secret" not in db.redact_url(url)
    assert db.redact_text(f"connecting to {url}", url).endswith("alice:***@db.example:5432/expenses?sslmode=require")


def test_environment_contract_and_version(tmp_path, monkeypatch):
    for var in ("DATABASE_URL", "FUEL_DATABASE_URL", "DB_PATH", "GAS_DB_PATH"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.database_url == db.sqlite_url_for_path(tmp_path / "expenses.db")
        assert settings.fuel_database_url == db.sqlite_url_for_path(tmp_path / "gas.db")

        monkeypatch.setenv("DB_PATH", str(tmp_path / "legacy.db"))
        monkeypatch.setenv("GAS_DB_PATH", str(tmp_path / "legacy-gas.db"))
        get_settings.cache_clear()
        settings = get_settings()
        assert settings.database_url == db.sqlite_url_for_path(tmp_path / "legacy.db")
        assert settings.fuel_database_url == db.sqlite_url_for_path(tmp_path / "legacy-gas.db")
        assert settings.db_path == tmp_path / "legacy.db"
        assert settings.gas_db_path == tmp_path / "legacy-gas.db"

        monkeypatch.setenv("DATABASE_URL", "postgresql://alice:secret@db/example")
        monkeypatch.setenv("DB_CONNECT_TIMEOUT", "3.5")
        get_settings.cache_clear()
        settings = get_settings()
        assert settings.database_url == "postgresql://alice:secret@db/example"
        assert settings.db_connect_timeout == 3.5
        assert "secret" not in db.redact_url(settings.database_url)

        monkeypatch.setenv("APP_VERSION", "9.8.7-test")
        assert get_version() == "9.8.7-test"
    finally:
        get_settings.cache_clear()
