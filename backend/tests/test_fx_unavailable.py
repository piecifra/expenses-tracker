"""P6.8-A: unavailable generic FX rates, nullable storage and retry."""
from __future__ import annotations

import json

import pytest

from app import db, fx, gas
from app.config import get_settings

DAY = "2026-09-15"
CHF_EUR = 1.10
CHF_USD = 0.90


def _put(client, primary, secondary):
    r = client.put(
        "/api/settings/currencies", json={"primary": primary, "secondary": secondary}
    )
    assert r.status_code == 200, r.text


def _seed_fx(date_iso=DAY, rate=CHF_EUR):
    conn = db.connect()
    try:
        conn.execute(
            conn.dialect.upsert(
                "fx_rates", ["date", "chf_eur", "source"], ["date"],
                update_columns=["chf_eur", "source"],
            ),
            (date_iso, rate, "test"),
        )
        conn.commit()
    finally:
        conn.close()


def _seed_pair(date_iso, base, quote, rate):
    conn = db.connect()
    try:
        conn.execute(
            conn.dialect.upsert(
                "fx_rates_ccy", ["date", "base", "quote", "rate", "source"],
                ["date", "base", "quote"], update_columns=["rate", "source"],
            ),
            (date_iso, base, quote, rate, "test"),
        )
        conn.commit()
    finally:
        conn.close()


def _category(client):
    return client.get("/api/meta").json()["categories"][0]["id"]


def _snapshot(conn, tables):
    return {
        table: sorted(
            (dict(r) for r in conn.execute(f"SELECT * FROM {table}")),
            key=lambda row: json.dumps(row, sort_keys=True, default=str),
        )
        for table in tables
    }


# --------------------------------------------------------------------- core
def test_generic_missing_rate_is_unavailable_not_one(conn):
    assert fx.get_rate(conn, DAY, "USD", "USD") == (1.0, "identity")
    assert fx.get_rate(conn, DAY, "USD", "CHF") == (None, "unavailable")

    rate, chf, eur = fx.canonical_amounts(conn, 1_000_000, "VND", DAY)
    assert rate == pytest.approx(get_settings().default_fx)
    assert chf is None and eur is None
    assert fx.convert_generic(10, "USD", None, 1.1) == (None, None)
    assert fx.convert_generic(10, "USD", 0.9, None) == (None, None)

    book = fx.rate_book(conn)
    assert fx.display_amount(book, 1_000_000, "VND", DAY, "CHF", None, None) is None
    assert fx.display_amount(book, 1_000_000, "VND", DAY, "EUR", None, None) is None
    assert fx.display_amount(book, 1_000_000, "VND", DAY, "VND", None, None) == 1_000_000
    assert fx.display_amount_ex(book, 1_000_000, "VND", DAY, "CHF", None, None) == (
        None, "unavailable",
    )
    assert fx.display_amount_ex(book, 1_000_000, "VND", DAY, "VND", None, None) == (
        1_000_000, "identity",
    )


def test_valid_generic_rates_keep_their_numbers_and_sources(conn):
    conn.execute(
        conn.dialect.upsert(
            "fx_rates", ["date", "chf_eur", "source"], ["date"],
            update_columns=["chf_eur", "source"],
        ),
        (DAY, CHF_EUR, "test"),
    )
    conn.execute(
        conn.dialect.upsert(
            "fx_rates_ccy", ["date", "base", "quote", "rate", "source"],
            ["date", "base", "quote"], update_columns=["rate", "source"],
        ),
        (DAY, "CHF", "USD", CHF_USD, "test"),
    )
    conn.commit()
    rate, chf, eur = fx.canonical_amounts(conn, 90, "USD", DAY)
    assert rate == pytest.approx(CHF_EUR)
    assert chf == pytest.approx(100.0)
    assert eur == pytest.approx(110.0)
    book = fx.rate_book(conn)
    assert fx.display_amount(book, 90, "USD", DAY, "CHF", chf, eur) == pytest.approx(100.0)
    assert fx.display_amount_ex(book, 90, "USD", DAY, "CHF", chf, eur) == (
        pytest.approx(100.0), "stored",
    )
    assert fx.display_amount_ex(book, 90, "USD", DAY, "GBP", chf, eur)[1] == "unavailable"


# ---------------------------------------------------------------------- API
def test_fx_endpoint_reports_available_flag(logged_in):
    _seed_fx()
    _seed_pair(DAY, "CHF", "USD", CHF_USD)
    r = logged_in.get("/api/fx", params={"date": DAY, "base": "CHF", "quote": "USD"})
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True
    assert body["rate"] == pytest.approx(CHF_USD)

    r = logged_in.get("/api/fx", params={"date": DAY, "base": "USD", "quote": "GBP"})
    assert r.status_code == 200
    assert r.json() == {
        "date": DAY, "base": "USD", "quote": "GBP", "rate": None,
        "source": "unavailable", "available": False,
    }

    # Legacy response keeps its exact shape.
    r = logged_in.get("/api/fx", params={"date": DAY})
    assert r.json() == {"date": DAY, "chf_eur": CHF_EUR, "source": "test"}


def test_usd_write_paths_store_null_canonicals_and_keep_rows(logged_in):
    _put(logged_in, "CHF", "USD")
    category = _category(logged_in)
    r = logged_in.post("/api/expenses", json={
        "name": "Hanoi hotel", "amount": 1_000_000, "currency": "USD",
        "date": DAY, "category_id": category,
    })
    assert r.status_code == 201, r.text
    expense = r.json()
    assert expense["amount"] == 1_000_000
    assert expense["currency"] == "USD"
    assert expense["fx_chf_eur"] is None
    assert expense["amount_chf"] is None and expense["amount_eur"] is None
    assert expense["fx_unavailable"] is True
    assert expense["amount_chf_unavailable"] is True
    assert expense["amount_eur_unavailable"] is True
    assert expense["fx_missing"] == {"base": "USD", "quote": "CHF", "date": DAY}

    conn = db.connect()
    try:
        stored = conn.execute(
            "SELECT amount, currency, fx_chf_eur, amount_chf, amount_eur FROM expenses WHERE id = ?",
            (expense["id"],),
        ).fetchone()
        assert tuple(stored) == (1_000_000, "USD", None, None, None)
        allocations = conn.execute(
            "SELECT amount_chf, amount_eur FROM daily_allocation WHERE expense_id = ?",
            (expense["id"],),
        ).fetchall()
        assert allocations and all(tuple(a) == (None, None) for a in allocations)
    finally:
        conn.close()

    r = logged_in.post("/api/income", json={
        "name": "USD invoice", "amount": 500, "currency": "USD", "date": DAY,
    })
    assert r.status_code == 201, r.text
    income = r.json()
    assert income["amount"] == 500 and income["currency"] == "USD"
    assert income["fx_chf_eur"] is None
    assert income["amount_chf"] is None and income["amount_eur"] is None
    assert income["fx_unavailable"] is True
    assert income["amount_chf_unavailable"] is True
    assert income["amount_eur_unavailable"] is True
    assert income["fx_missing"] == {"base": "USD", "quote": "CHF", "date": DAY}

    r = logged_in.post("/api/gas", json={
        "date": DAY, "odometer": 12000, "liters": 40,
        "price_per_liter": 1.8, "currency": "USD",
    })
    assert r.status_code == 201, r.text
    fill = r.json()
    assert fill["total_price"] == pytest.approx(72)
    assert fill["fx_chf_eur"] is None
    assert fill["total_chf"] is None and fill["total_eur"] is None
    assert fill["fx_unavailable"] is True
    assert fill["total_chf_unavailable"] is True
    assert fill["total_eur_unavailable"] is True
    assert fill["fx_missing"] == {"base": "USD", "quote": "CHF", "date": DAY}
    fuel = gas.connect()
    try:
        row = fuel.execute(
            "SELECT total_price, currency, fx_chf_eur, total_chf, total_eur FROM fillups WHERE id = ?",
            (fill["id"],),
        ).fetchone()
        assert tuple(row) == (72, "USD", None, None, None)
    finally:
        fuel.close()


def test_retry_fills_null_canonicals_and_rebuilds_allocations(logged_in):
    _put(logged_in, "CHF", "USD")
    category = _category(logged_in)
    r = logged_in.post("/api/expenses", json={
        "name": "USD shop", "amount": 90, "currency": "USD", "date": DAY,
        "category_id": category, "days": 3,
    })
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    r = logged_in.post("/api/income", json={
        "name": "USD salary", "amount": 45, "currency": "USD", "date": DAY,
    })
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    r = logged_in.post("/api/gas", json={
        "date": DAY, "odometer": 13000, "liters": 40,
        "price_per_liter": 1.8, "currency": "USD",
    })
    assert r.status_code == 201, r.text
    fid = r.json()["id"]

    _seed_fx()
    _seed_pair(DAY, "CHF", "USD", CHF_USD)
    r = logged_in.post("/api/fx/retry")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {
        "expenses_resolved": 1, "income_resolved": 1, "fuel_resolved": 1,
        "still_unavailable": [],
    }

    conn = db.connect()
    try:
        exp = conn.execute(
            "SELECT fx_chf_eur, amount_chf, amount_eur FROM expenses WHERE id = ?", (eid,)
        ).fetchone()
        assert exp[0] == pytest.approx(CHF_EUR)
        assert exp[1] == pytest.approx(100.0)
        assert exp[2] == pytest.approx(110.0)
        alloc = conn.execute(
            "SELECT amount_chf, amount_eur FROM daily_allocation WHERE expense_id = ? ORDER BY day",
            (eid,),
        ).fetchall()
        assert len(alloc) == 3
        assert sum(a[0] for a in alloc) == pytest.approx(100.0)
        assert sum(a[1] for a in alloc) == pytest.approx(110.0)
        inc = conn.execute(
            "SELECT amount_chf, amount_eur FROM income WHERE id = ?", (iid,)
        ).fetchone()
        assert inc[0] == pytest.approx(50.0) and inc[1] == pytest.approx(55.0)
    finally:
        conn.close()
    fuel = gas.connect()
    try:
        row = fuel.execute(
            "SELECT total_chf, total_eur FROM fillups WHERE id = ?", (fid,)
        ).fetchone()
        assert row[0] == pytest.approx(80.0) and row[1] == pytest.approx(88.0)
    finally:
        fuel.close()


def test_retry_can_limit_expense_ids_and_report_still_unavailable(logged_in):
    _put(logged_in, "CHF", "USD")
    category = _category(logged_in)
    ids = []
    for name in ("first", "second"):
        r = logged_in.post("/api/expenses", json={
            "name": name, "amount": 90, "currency": "USD", "date": DAY,
            "category_id": category,
        })
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])

    r = logged_in.post("/api/fx/retry", json={"ids": [ids[0]]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["expenses_resolved"] == 0
    assert body["still_unavailable"] == [{
        "kind": "expense", "id": ids[0], "name": "first",
        "currency": "USD", "date": DAY,
    }]

    _seed_pair(DAY, "CHF", "USD", CHF_USD)
    r = logged_in.post("/api/fx/retry", json={"ids": [ids[0]]})
    assert r.json()["expenses_resolved"] == 1
    conn = db.connect()
    try:
        assert conn.scalar("SELECT amount_chf FROM expenses WHERE id = ?", (ids[0],)) == pytest.approx(100.0)
        assert conn.scalar("SELECT amount_chf FROM expenses WHERE id = ?", (ids[1],)) is None
    finally:
        conn.close()


def test_importer_inserts_null_row_with_explicit_warning(logged_in):
    _put(logged_in, "CHF", "USD")
    csv_data = (
        "Name,Amount,Category,Currency,Date\n"
        f"Hanoi hotel,1000000,Food,USD,{DAY}\n"
    ).encode()
    r = logged_in.post(
        "/api/import", files={"file": ("missing-rate.csv", csv_data, "text/csv")},
        data={"dry_run": "false"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 1
    assert any(
        "exchange rate unavailable for USD on " + DAY in w and "conversion pending" in w
        for w in body["warnings"]
    )
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT amount, currency, amount_chf, amount_eur FROM expenses WHERE name = 'Hanoi hotel'"
        ).fetchone()
        assert tuple(row) == (1_000_000, "USD", None, None)
    finally:
        conn.close()


def test_fuel_import_inserts_null_row_with_warning(logged_in):
    _put(logged_in, "CHF", "USD")
    csv_data = (
        "Date,Km,Fuel amount,Price per liter,Total price,Currency\n"
        f"{DAY},14000,40,1.8,72,USD\n"
    ).encode()
    r = logged_in.post(
        "/api/gas/import", files={"file": ("missing-rate.csv", csv_data, "text/csv")},
        data={"dry_run": "false"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == 1
    assert any(
        "exchange rate unavailable for USD on " + DAY in w and "conversion pending" in w
        for w in body["warnings"]
    )
    fuel = gas.connect()
    try:
        row = fuel.execute(
            "SELECT total_price, currency, fx_chf_eur, total_chf, total_eur FROM fillups"
        ).fetchone()
        assert tuple(row) == (72, "USD", None, None, None)
    finally:
        fuel.close()


# --------------------------------------------------------------- migrations
def test_v10_to_v11_and_fuel_v3_to_v4_preserve_rows_and_allow_null(tmp_path):
    main = db.connect(tmp_path / "v10.db")
    fuel = gas.connect(tmp_path / "fuel-v3.db")
    try:
        for version, sql in enumerate(db.MIGRATIONS[:10], start=1):
            main.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
        main.execute("INSERT INTO categories(id, name, color) VALUES (1, 'Food', '#111111')")
        main.execute(
            "INSERT INTO expenses(id, name, amount, currency, date, fx_chf_eur, amount_chf, "
            "amount_eur, category_id) VALUES (42, 'Pizza', 20, 'CHF', ?, 1.1, 20, 22, 1)",
            (DAY,),
        )
        main.execute(
            "INSERT INTO daily_allocation(expense_id, day, amount_chf, amount_eur) "
            "VALUES (42, ?, 20, 22)", (DAY,),
        )
        main.execute(
            "INSERT INTO income(id, name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur) "
            "VALUES (7, 'Salary', 2000, 'CHF', ?, 1.1, 2000, 2200)", (DAY,),
        )
        main.commit()
        tables = ["expenses", "daily_allocation", "income"]
        before_main = _snapshot(main, tables)

        for version, sql in enumerate(gas.SCHEMA[:3], start=1):
            fuel.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
        fuel.execute(
            "INSERT INTO fillups(id, date, odometer, liters, price_per_liter, total_price, "
            "currency, full_tank, fx_chf_eur, total_chf, total_eur) "
            "VALUES (7, ?, 12345, 40, 1.8, 72, 'EUR', 1, 1.1, 65.45, 72)", (DAY,),
        )
        fuel.commit()
        before_fuel = _snapshot(fuel, ["fillups"])

        result = db.migrate(main, backup_dir=tmp_path / "backups")
        assert result.from_version == 10 and result.applied == [11]
        fuel_result = gas.migrate(fuel)
        assert fuel_result.from_version == 3 and fuel_result.applied == [4]
        assert _snapshot(main, tables) == before_main
        assert _snapshot(fuel, ["fillups"]) == before_fuel

        for table, columns in {
            "expenses": ("fx_chf_eur", "amount_chf", "amount_eur"),
            "income": ("fx_chf_eur", "amount_chf", "amount_eur"),
            "daily_allocation": ("amount_chf", "amount_eur"),
        }.items():
            info = {r[1]: r for r in main.execute(f"PRAGMA table_info({table})")}
            for column in columns:
                assert info[column][3] == 0, (table, column, "still NOT NULL")
        info = {r[1]: r for r in fuel.execute("PRAGMA table_info(fillups)")}
        for column in ("fx_chf_eur", "total_chf", "total_eur"):
            assert info[column][3] == 0, ("fillups", column, "still NOT NULL")
        assert main.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        main.close()
        fuel.close()