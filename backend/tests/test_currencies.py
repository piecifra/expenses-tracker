"""Currency catalog, settings API, generic FX and v10/v11 migrations (P6.1/P6.8)."""
from __future__ import annotations

import json
import sqlite3

import pytest

from app import currencies, db, fx, gas

DAY = "2026-09-15"
CHF_EUR = 1.10
CHF_USD = 0.90
CHF_GBP = 0.50

SUPPORTED = {
    "AUD", "BRL", "CAD", "CHF", "CNY", "CZK", "DKK", "EUR", "GBP", "HKD",
    "HUF", "IDR", "ILS", "INR", "ISK", "JPY", "KRW", "MXN", "MYR", "NOK",
    "NZD", "PHP", "PLN", "RON", "SEK", "SGD", "THB", "TRY", "USD", "ZAR",
}


def _cfg(client):
    r = client.get("/api/settings/currencies")
    assert r.status_code == 200, r.text
    return r.json()


def _put(client, primary, secondary):
    return client.put(
        "/api/settings/currencies", json={"primary": primary, "secondary": secondary}
    )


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


def _snapshot(conn, tables):
    out = {}
    for table in tables:
        out[table] = sorted(
            (dict(r) for r in conn.execute(f"SELECT * FROM {table}")),
            key=lambda row: json.dumps(row, sort_keys=True, default=str),
        )
    return out


# ------------------------------------------------------------------ catalog
def test_catalog_helpers_are_static_and_complete():
    assert set(currencies.SUPPORTED_CURRENCIES) == SUPPORTED
    assert currencies.normalise(" usd ") == "USD"
    assert currencies.normalise(None) == ""
    assert currencies.is_supported("eur")
    assert not currencies.is_supported("XXX")
    assert currencies.currency_name("chf") == "Swiss franc"
    assert currencies.currency_name("XXX") is None
    assert currencies.default_config() == {"primary": "CHF", "secondary": "EUR"}
    catalog = currencies.catalog()
    assert {entry["code"] for entry in catalog} == SUPPORTED
    assert all(entry["name"] for entry in catalog)
    # Validation never touches the network: no settings/database needed.
    assert currencies.validate_config(" usd ", "") == {"primary": "USD", "secondary": None}
    assert currencies.validate_config("USD", "gbp") == {"primary": "USD", "secondary": "GBP"}
    for primary, secondary in (("XXX", None), ("", None), ("USD", "USD"), ("USD", "XXX")):
        with pytest.raises(currencies.CurrencyConfigError):
            currencies.validate_config(primary, secondary)


# --------------------------------------------------------- configuration API
def test_configuration_defaults_single_dual_and_validation(logged_in):
    defaults = _cfg(logged_in)
    assert (defaults["primary"], defaults["secondary"], defaults["mode"]) == ("CHF", "EUR", "dual")
    assert set(defaults["enabled"]) == {"CHF", "EUR"}
    assert {c["code"] for c in defaults["supported"]} == SUPPORTED
    meta = logged_in.get("/api/meta").json()
    assert meta["currencies"] == defaults
    assert meta["defaults"]["currency"] == "CHF"

    assert _put(logged_in, "CHF", None).status_code == 200
    cfg = _cfg(logged_in)
    assert cfg["secondary"] is None and cfg["mode"] == "single" and cfg["enabled"] == ["CHF"]
    assert logged_in.get("/api/meta").json()["currencies"]["enabled"] == ["CHF"]

    assert _put(logged_in, "EUR", None).status_code == 200
    cfg = _cfg(logged_in)
    assert cfg["mode"] == "single" and cfg["enabled"] == ["EUR"]
    # No recent expense exists, so the default follows the primary.
    assert logged_in.get("/api/meta").json()["defaults"]["currency"] == "EUR"

    assert _put(logged_in, "CHF", "EUR").status_code == 200
    assert set(_cfg(logged_in)["enabled"]) == {"CHF", "EUR"}
    assert _put(logged_in, "USD", "GBP").status_code == 200
    cfg = _cfg(logged_in)
    assert cfg["mode"] == "dual" and set(cfg["enabled"]) == {"USD", "GBP"}
    assert set(_cfg(logged_in)["supported"][0]) == {"code", "name"}
    assert logged_in.get("/api/meta").json()["currencies"]["mode"] == "dual"

    before = _cfg(logged_in)
    for bad in (
        {"primary": "XXX", "secondary": "EUR"},
        {"primary": "", "secondary": None},
        {"primary": "USD", "secondary": "USD"},
        {"primary": "USD", "secondary": "XXX"},
        {"primary": "USD"},  # secondary is required; null explicitly means single
    ):
        r = logged_in.put("/api/settings/currencies", json=bad)
        assert r.status_code == 422, (bad, r.status_code, r.text)
        assert _cfg(logged_in) == before


def test_config_change_never_rewrites_stored_rows(logged_in):
    assert _put(logged_in, "CHF", "EUR").status_code == 200
    _seed_fx()
    meta = logged_in.get("/api/meta").json()
    category = meta["categories"][0]["id"]
    for name, currency, amount in (("CHF row", "CHF", 20), ("EUR row", "EUR", 110)):
        r = logged_in.post("/api/expenses", json={
            "name": name, "amount": amount, "currency": currency, "date": DAY,
            "category_id": category, "fx_chf_eur": CHF_EUR,
        })
        assert r.status_code == 201, r.text
    r = logged_in.post("/api/income", json={
        "name": "Salary", "amount": 500, "currency": "CHF", "date": DAY,
    })
    assert r.status_code == 201, r.text
    r = logged_in.post("/api/gas", json={
        "date": DAY, "odometer": 10000, "liters": 40, "price_per_liter": 1.8,
        "total_price": 72, "currency": "EUR",
    })
    assert r.status_code == 201, r.text

    conn = db.connect()
    fuel = gas.connect()
    try:
        before_main = _snapshot(conn, ["expenses", "daily_allocation", "fx_rates", "fx_rates_ccy", "income"])
        before_fuel = _snapshot(fuel, ["fillups"])
    finally:
        conn.close()
        fuel.close()

    for primary, secondary in (("CHF", None), ("EUR", None), ("CHF", "EUR"),
                               ("USD", "GBP"), ("CHF", "EUR")):
        assert _put(logged_in, primary, secondary).status_code == 200

    conn = db.connect()
    fuel = gas.connect()
    try:
        assert _snapshot(conn, ["expenses", "daily_allocation", "fx_rates", "fx_rates_ccy", "income"]) == before_main
        assert _snapshot(fuel, ["fillups"]) == before_fuel
    finally:
        conn.close()
        fuel.close()


# ------------------------------------------------------------- alternative CRUD
def test_usd_gbp_crud_stores_canonical_amounts_and_rates(logged_in):
    assert _put(logged_in, "USD", "GBP").status_code == 200
    _seed_fx(DAY, CHF_EUR)
    _seed_pair(DAY, "CHF", "USD", CHF_USD)
    _seed_pair(DAY, "CHF", "GBP", CHF_GBP)
    meta = logged_in.get("/api/meta").json()
    category = meta["categories"][0]["id"]

    r = logged_in.post("/api/expenses", json={
        "name": "USD shop", "amount": 90, "currency": "USD", "date": DAY,
        "category_id": category,
    })
    assert r.status_code == 201, r.text
    row = r.json()
    assert row["currency"] == "USD"
    assert row["fx_chf_eur"] == pytest.approx(CHF_EUR)
    assert row["amount_chf"] == pytest.approx(100.0, abs=0.01)
    assert row["amount_eur"] == pytest.approx(110.0, abs=0.01)

    r = logged_in.post("/api/income", json={
        "name": "GBP salary", "amount": 50, "currency": "GBP", "date": DAY,
    })
    assert r.status_code == 201, r.text
    income = r.json()
    assert income["amount_chf"] == pytest.approx(100.0, abs=0.01)
    assert income["amount_eur"] == pytest.approx(110.0, abs=0.01)

    r = logged_in.post("/api/gas", json={
        "date": DAY, "odometer": 12000, "liters": 50, "price_per_liter": 1.8,
        "total_price": 90, "currency": "USD",
    })
    assert r.status_code == 201, r.text
    fill = r.json()
    assert fill["total_chf"] == pytest.approx(100.0, abs=0.01)
    assert fill["total_eur"] == pytest.approx(110.0, abs=0.01)

    # Budgets, goals and payment methods accept supported currencies too.
    r = logged_in.put("/api/budgets", json={
        "total": {"amount": 4000, "currency": "GBP"},
        "categories": [{"category_id": category, "amount": 150, "currency": "USD"}],
    })
    assert r.status_code == 200, r.text
    r = logged_in.post("/api/goals", json={
        "name": "USD goal", "target": 500, "currency": "USD",
    })
    assert r.status_code == 201, r.text
    r = logged_in.post("/api/payment_methods", json={
        "name": "USD card", "is_card": True, "cycle_day": 1,
    })
    assert r.status_code == 201, r.text
    assert r.json()["currency"] == "USD"  # omitted => configured primary

    # A disabled currency is rejected for a new row.
    r = logged_in.post("/api/expenses", json={
        "name": "CHF should fail", "amount": 10, "currency": "CHF", "date": DAY,
        "category_id": category,
    })
    assert r.status_code == 422, r.text
    assert "not enabled" in r.text

    # Stored generic pairs and a non-EUR cross rate need no network call.
    conn = db.connect()
    try:
        rate, source = fx.get_rate(conn, DAY, "USD", "GBP")
        assert rate == pytest.approx(CHF_GBP / CHF_USD)
        assert source == "derived"
    finally:
        conn.close()


def test_editing_keeps_a_now_disabled_currency(logged_in):
    assert _put(logged_in, "CHF", "EUR").status_code == 200
    meta = logged_in.get("/api/meta").json()
    category = meta["categories"][0]["id"]
    r = logged_in.post("/api/expenses", json={
        "name": "Old EUR", "amount": 110, "currency": "EUR", "date": DAY,
        "category_id": category, "fx_chf_eur": CHF_EUR,
    })
    assert r.status_code == 201, r.text
    eid = r.json()["id"]

    assert _put(logged_in, "CHF", None).status_code == 200
    # New EUR rows are rejected...
    r = logged_in.post("/api/expenses", json={
        "name": "New EUR", "amount": 10, "currency": "EUR", "date": DAY,
        "category_id": category,
    })
    assert r.status_code == 422
    # ...but the existing EUR row can keep its recorded currency and rate.
    r = logged_in.put(f"/api/expenses/{eid}", json={
        "name": "Old EUR edited", "amount": 110, "currency": "EUR", "date": DAY,
        "category_id": category, "notes": "kept currency",
    })
    assert r.status_code == 200, r.text
    edited = r.json()
    assert edited["currency"] == "EUR"
    assert edited["fx_chf_eur"] == pytest.approx(CHF_EUR)
    assert edited["amount_chf"] == pytest.approx(100.0, abs=0.01)
    assert edited["amount_eur"] == pytest.approx(110.0, abs=0.01)


# ------------------------------------------------------------------- migrations
def _fill_v9_database(conn):
    for version, sql in enumerate(db.MIGRATIONS[:9], start=1):
        conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
    conn.execute("INSERT INTO categories(id, name, color) VALUES (1, 'Food', '#111111')")
    conn.execute("INSERT INTO cards(id, name) VALUES (1, 'Visa')")
    conn.execute("INSERT INTO payment_methods(id, name, card_id, reviewed, sort) VALUES (1, 'Visa', 1, 1, 0)")
    conn.execute("INSERT INTO trips(id, name, country) VALUES (1, 'Paris', 'FR')")
    conn.execute("INSERT INTO fx_rates(date, chf_eur, source) VALUES (?, ?, 'ecb')", (DAY, CHF_EUR))
    conn.execute(
        "INSERT INTO expenses(id, name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, "
        "category_id, notes, trip_id, payment_method_id, client_id, created_at, updated_at, country) "
        "VALUES (42, 'Pizza', 20, 'CHF', ?, ?, 20, 22, 1, 'keep', 1, 1, 'cli-42', "
        "'2020-01-02T03:04:05', '2020-01-02T03:04:05', 'CH')",
        (DAY, CHF_EUR),
    )
    conn.execute(
        "INSERT INTO expenses(id, name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, "
        "category_id, notes, created_at, updated_at, country) "
        "VALUES (43, 'Museum', 110, 'EUR', ?, ?, 100, 110, 1, 'old EUR', "
        "'2020-01-02T03:04:05', '2020-01-02T03:04:05', 'FR')",
        (DAY, CHF_EUR),
    )
    conn.execute("INSERT INTO daily_allocation(expense_id, day, amount_chf, amount_eur) VALUES (42, ?, 20, 22)", (DAY,))
    conn.execute("INSERT INTO daily_allocation(expense_id, day, amount_chf, amount_eur) VALUES (43, ?, 100, 110)", (DAY,))
    conn.execute(
        "INSERT INTO income(id, name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur) "
        "VALUES (7, 'Salary', 2000, 'CHF', ?, ?, 2000, 2200)",
        (DAY, CHF_EUR),
    )
    conn.execute("INSERT INTO budgets(category_id, amount, currency) VALUES (1, 200, 'EUR')")
    conn.execute("INSERT INTO goals(id, name, target, currency) VALUES (3, 'House', 50000, 'EUR')")
    conn.execute("INSERT INTO goal_contributions(id, goal_id, date, amount) VALUES (5, 3, ?, 1000)", (DAY,))
    conn.execute("INSERT INTO settings(key, value) VALUES ('custom', 'kept')")
    conn.commit()


def _fill_fuel_v2(fuel):
    for version, sql in enumerate(gas.SCHEMA[:2], start=1):
        fuel.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
    fuel.execute(
        "INSERT INTO fillups(id, date, odometer, liters, price_per_liter, total_price, currency, "
        "full_tank, fx_chf_eur, total_chf, total_eur, notes, created_at) "
        "VALUES (7, ?, 12345, 40, 1.8, 72, 'EUR', 1, ?, 65.45, 72, 'keep me', "
        "'2020-01-02T03:04:05')",
        (DAY, CHF_EUR),
    )
    fuel.execute("INSERT INTO settings(key, value) VALUES ('tank_liters', '45')")
    fuel.commit()


def test_v9_to_latest_and_fuel_v2_to_latest_preserve_every_row(tmp_path):
    main_path = tmp_path / "populated-v9.db"
    fuel_path = tmp_path / "populated-fuel-v2.db"
    conn = db.connect(main_path)
    fuel = gas.connect(fuel_path)
    try:
        _fill_v9_database(conn)
        _fill_fuel_v2(fuel)
        tables = ["expenses", "daily_allocation", "fx_rates", "income", "budgets", "goals", "goal_contributions"]
        before_main = _snapshot(conn, tables)
        before_fuel = _snapshot(fuel, ["fillups"])

        result = db.migrate(conn, backup_dir=tmp_path / "backups")
        assert result.from_version == 9
        assert result.applied == [10, 11]
        assert result.backup_path is not None and result.backup_path.exists()
        assert conn.scalar("PRAGMA user_version") == 11

        fuel_result = gas.migrate(fuel)
        assert fuel_result.from_version == 2
        assert fuel_result.applied == [3, 4]
        assert fuel_result.backup_path is not None and fuel_result.backup_path.exists()
        assert fuel.scalar("PRAGMA user_version") == 4

        assert _snapshot(conn, tables) == before_main
        assert _snapshot(fuel, ["fillups"]) == before_fuel
        assert conn.scalar("SELECT value FROM settings WHERE key='custom'") == "kept"
        assert conn.scalar(
            "SELECT COUNT(*) FROM settings WHERE key IN ('currency_primary','currency_secondary')"
        ) == 0
        assert conn.scalar("SELECT COUNT(*) FROM fx_rates_ccy") == 0

        # The CHECK is gone in both databases.
        conn.execute(
            "INSERT INTO expenses(name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, "
            "category_id) VALUES ('USD after upgrade', 10, 'USD', ?, 1.0, 9, 9.9, 1)", (DAY,)
        )
        conn.commit()
        assert conn.scalar("SELECT currency FROM expenses WHERE name='USD after upgrade'") == "USD"
        fuel.execute(
            "INSERT INTO fillups(date, odometer, liters, price_per_liter, total_price, currency, "
            "full_tank, fx_chf_eur, total_chf, total_eur) VALUES (?, 13000, 40, 1.8, 72, 'USD', 1, 1, 72, 79.2)",
            (DAY,),
        )
        fuel.commit()
        assert fuel.scalar("SELECT currency FROM fillups WHERE odometer=13000") == "USD"
    finally:
        conn.close()
        fuel.close()

    # The migration backup is a real pre-v10 database.
    backup = sqlite3.connect(result.backup_path)
    try:
        assert backup.execute("PRAGMA user_version").fetchone()[0] == 9
        assert backup.execute(
            "SELECT COUNT(*) FROM pragma_table_info('expenses') WHERE name='deleted_at'"
        ).fetchone()[0] == 1
    finally:
        backup.close()

    # A fresh v11 database already accepts any supported currency.
    fresh = db.connect(tmp_path / "fresh.db")
    try:
        db.migrate(fresh, backup=False)
        fresh.execute(
            "INSERT INTO categories(name, color) VALUES ('Mine', '#010203')"
        )
        category = fresh.scalar("SELECT id FROM categories LIMIT 1")
        fresh.execute(
            "INSERT INTO expenses(name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, "
            "category_id) VALUES ('USD fresh', 10, 'USD', ?, 1.0, 9, 9.9, ?)", (DAY, category)
        )
        fresh.commit()
        assert fresh.scalar("PRAGMA user_version") == 11
        assert fresh.scalar("SELECT currency FROM expenses WHERE name='USD fresh'") == "USD"
    finally:
        fresh.close()

    # Refuse-newer behaviour is unchanged.
    newer = db.connect(tmp_path / "newer.db")
    try:
        newer.executescript("CREATE TABLE future_data(id);\nPRAGMA user_version = 99;")
        with pytest.raises(db.SchemaTooNewError):
            db.migrate(newer)
    finally:
        newer.close()


# ---------------------------------------------------------------------- FX
def test_fx_skips_network_when_stored_data_answers(conn, monkeypatch):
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

    def boom(*args, **kwargs):
        raise AssertionError("unexpected FX network call")

    monkeypatch.setattr(fx, "_fetch_one", boom, raising=False)
    monkeypatch.setattr(fx, "_fetch_series", boom, raising=False)
    monkeypatch.setattr(fx, "_fetch_series_quotes", boom, raising=False)
    monkeypatch.setattr(fx, "_fetch_pair", boom, raising=False)
    monkeypatch.setattr(fx.httpx, "get", boom, raising=False)

    assert fx.get_rate(conn, DAY, "USD", "USD") == (1.0, "identity")
    canonical, source = fx.get_rate(conn, DAY, "CHF", "EUR")
    assert canonical == pytest.approx(CHF_EUR) and source == "test"
    assert fx.get_rate(conn, DAY, "EUR", "CHF")[0] == pytest.approx(1 / CHF_EUR)
    assert fx.get_rate(conn, DAY, "USD", "CHF")[0] == pytest.approx(1 / CHF_USD)
    # A stored cross through CHF answers USD/GBP if both legs exist.
    conn.execute(
        conn.dialect.upsert(
            "fx_rates_ccy", ["date", "base", "quote", "rate", "source"],
            ["date", "base", "quote"], update_columns=["rate", "source"],
        ),
        (DAY, "CHF", "GBP", CHF_GBP, "test"),
    )
    conn.commit()
    assert fx.get_rate(conn, DAY, "USD", "GBP")[0] == pytest.approx(CHF_GBP / CHF_USD)

    rate, chf, eur = fx.canonical_amounts(conn, 90, "USD", DAY)
    assert rate == pytest.approx(CHF_EUR)
    assert chf == pytest.approx(100.0, abs=0.01)
    assert eur == pytest.approx(110.0, abs=0.01)
    # The CHF/EUR formulas are still byte-for-byte the historical ones.
    chf, eur = fx.convert(110, "EUR", CHF_EUR)
    assert chf == pytest.approx(100.0) and eur == 110
    chf, eur = fx.convert(100, "CHF", CHF_EUR)
    assert chf == 100 and eur == pytest.approx(110.0)


# ------------------------------------------------------------- /api/fx
def test_fx_endpoint_legacy_response_unchanged(logged_in):
    _seed_fx(DAY, CHF_EUR)
    r = logged_in.get("/api/fx", params={"date": DAY})
    assert r.status_code == 200, r.text
    assert r.json() == {"date": DAY, "chf_eur": CHF_EUR, "source": "test"}


def test_fx_endpoint_returns_generic_pair_rate(logged_in):
    _seed_fx(DAY, CHF_EUR)
    _seed_pair(DAY, "CHF", "USD", CHF_USD)
    _seed_pair(DAY, "CHF", "GBP", CHF_GBP)

    r = logged_in.get("/api/fx", params={"date": DAY, "base": "CHF", "quote": "USD"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["base"], body["quote"]) == ("CHF", "USD")
    assert body["rate"] == pytest.approx(CHF_USD)
    assert body["source"] == "test"

    # Lowercase input is normalised; two stored CHF legs answer the cross
    # without a direct USD/GBP row.
    r = logged_in.get("/api/fx", params={"date": DAY, "base": "usd", "quote": "gbp"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["base"], body["quote"]) == ("USD", "GBP")
    assert body["rate"] == pytest.approx(CHF_GBP / CHF_USD)
    assert body["source"] == "derived"

    # The canonical pair exposes the generic rate and keeps the legacy field.
    r = logged_in.get("/api/fx", params={"date": DAY, "base": "CHF", "quote": "EUR"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rate"] == pytest.approx(CHF_EUR)
    assert body["chf_eur"] == pytest.approx(CHF_EUR)


def test_fx_endpoint_rejects_invalid_pairs(logged_in):
    for params in (
        {"base": "XXX", "quote": "USD"},
        {"base": "USD", "quote": "XXX"},
        {"base": "USD", "quote": "USD"},
        {"base": "usd", "quote": "USD"},
        {"base": "USD"},
        {"quote": "USD"},
        {"base": "", "quote": "USD"},
    ):
        r = logged_in.get("/api/fx", params={"date": DAY, **params})
        assert r.status_code == 422, (params, r.status_code, r.text)


def test_fx_endpoint_fx_disabled_uses_stored_or_unavailable_without_network(logged_in, monkeypatch):
    _seed_fx(DAY, CHF_EUR)
    _seed_pair(DAY, "CHF", "USD", CHF_USD)

    def boom(*args, **kwargs):
        raise AssertionError("unexpected FX network call")

    monkeypatch.setattr(fx, "_fetch_one", boom, raising=False)
    monkeypatch.setattr(fx, "_fetch_series", boom, raising=False)
    monkeypatch.setattr(fx, "_fetch_series_quotes", boom, raising=False)
    monkeypatch.setattr(fx, "_fetch_pair", boom, raising=False)
    monkeypatch.setattr(fx.httpx, "get", boom, raising=False)

    # Legacy lookup still answers from the stored canonical row.
    r = logged_in.get("/api/fx", params={"date": DAY})
    assert r.status_code == 200, r.text
    assert r.json() == {"date": DAY, "chf_eur": CHF_EUR, "source": "test"}

    # A stored generic pair answers without a provider call.
    r = logged_in.get("/api/fx", params={"date": DAY, "base": "CHF", "quote": "USD"})
    assert r.status_code == 200, r.text
    assert r.json()["rate"] == pytest.approx(CHF_USD)
    assert r.json()["source"] == "test"

    # Nothing stored for this pair: explicit unavailable instead of a 1:1 default.
    r = logged_in.get("/api/fx", params={"date": DAY, "base": "USD", "quote": "GBP"})
    assert r.status_code == 200, r.text
    assert r.json() == {
        "date": DAY, "base": "USD", "quote": "GBP", "rate": None,
        "source": "unavailable", "available": False,
    }


# -------------------------------------------------------------- PostgreSQL
def test_pg_v8_to_latest_and_fuel_v2_to_latest_upgrade(pg_urls, tmp_path):
    if not pg_urls:
        pytest.skip("set TEST_DATABASE_URL to run PostgreSQL coverage")
    from app.db.pg_migrations import PG_FUEL_BASELINE, PG_MAIN_BASELINE

    main = db.Database.from_url(pg_urls["main"]).connect()
    try:
        main.execute("DROP SCHEMA public CASCADE")
        main.execute("CREATE SCHEMA public")
        main.commit()
        assert db.upgrade(main, [PG_MAIN_BASELINE], backup=False).applied == [8]
        category = main.insert("categories", {"name": "Food", "color": "#111111"})
        main.execute(
            "INSERT INTO expenses(name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, "
            "category_id, notes) VALUES ('Pizza', 20, 'CHF', ?, ?, 20, 22, ?, 'keep')",
            (DAY, CHF_EUR, category),
        )
        main.execute(
            "INSERT INTO daily_allocation(expense_id, day, amount_chf, amount_eur) "
            "VALUES ((SELECT id FROM expenses WHERE name='Pizza'), ?, 20, 22)", (DAY,)
        )
        main.execute(
            "INSERT INTO income(name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur) "
            "VALUES ('Salary', 2000, 'CHF', ?, ?, 2000, 2200)", (DAY, CHF_EUR)
        )
        main.commit()
        columns = {
            "expenses": "id, name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, category_id, notes",
            "daily_allocation": "expense_id, day, amount_chf, amount_eur",
            "income": "id, name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, notes",
        }
        before = {
            table: sorted(
                (dict(r) for r in main.execute(f"SELECT {cols} FROM {table}")),
                key=lambda row: json.dumps(row, sort_keys=True, default=str),
            )
            for table, cols in columns.items()
        }
        result = db.upgrade(main, db.effective_main_migrations(main), backup_dir=tmp_path / "backups")
        assert result.from_version == 8
        assert result.applied == [9, 10, 11]
        assert result.backup_path is not None
        after = {
            table: sorted(
                (dict(r) for r in main.execute(f"SELECT {cols} FROM {table}")),
                key=lambda row: json.dumps(row, sort_keys=True, default=str),
            )
            for table, cols in columns.items()
        }
        assert after == before
        main.execute(
            "INSERT INTO expenses(name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, "
            "category_id) VALUES ('USD', 10, 'USD', ?, 1.0, 9, 9.9, ?)", (DAY, category)
        )
        main.commit()
        assert main.scalar("SELECT COUNT(*) FROM fx_rates_ccy") == 0
        assert main.scalar("SELECT currency FROM expenses WHERE name='USD'") == "USD"
    finally:
        main.close()

    fuel = db.Database.from_url(pg_urls["fuel"]).connect()
    try:
        fuel.execute("DROP SCHEMA public CASCADE")
        fuel.execute("CREATE SCHEMA public")
        fuel.commit()
        db.upgrade(fuel, [PG_FUEL_BASELINE], name="gas", backup=False)
        fuel.execute(
            "INSERT INTO fillups(date, odometer, liters, price_per_liter, total_price, currency, "
            "full_tank, fx_chf_eur, total_chf, total_eur) VALUES (?, 12000, 40, 1.8, 72, 'EUR', 1, ?, 65.45, 72)",
            (DAY, CHF_EUR),
        )
        fuel.commit()
        before_fuel = _snapshot(fuel, ["fillups"])
        fuel_result = gas.migrate(fuel)
        assert fuel_result.from_version == 2
        assert fuel_result.applied == [3, 4]
        assert _snapshot(fuel, ["fillups"]) == before_fuel
        fuel.execute(
            "INSERT INTO fillups(date, odometer, liters, price_per_liter, total_price, currency, "
            "full_tank, fx_chf_eur, total_chf, total_eur) VALUES (?, 13000, 40, 1.8, 72, 'USD', 1, 1, 72, 79.2)",
            (DAY,),
        )
        fuel.commit()
        assert fuel.scalar("SELECT currency FROM fillups WHERE odometer=13000") == "USD"
    finally:
        fuel.close()
