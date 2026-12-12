"""P6.2 backend surfaces: generic display currencies, buckets, budgets, fuel and CSV."""
from __future__ import annotations

import pytest

from app import allocation, db, fx

DAY = "2026-09-15"
CHF_EUR = 1.10
CHF_USD = 0.90
CHF_GBP = 0.50


# ------------------------------------------------------------------ helpers
def _put(client, primary, secondary):
    r = client.put("/api/settings/currencies", json={"primary": primary, "secondary": secondary})
    assert r.status_code == 200, r.text
    return r.json()


def _seed_rates(*days: str, chf_eur=CHF_EUR, chf_usd=CHF_USD, chf_gbp=CHF_GBP):
    conn = db.connect()
    try:
        upsert_fx = conn.dialect.upsert(
            "fx_rates", ["date", "chf_eur", "source"], ["date"],
            update_columns=["chf_eur", "source"],
        )
        upsert_pair = conn.dialect.upsert(
            "fx_rates_ccy", ["date", "base", "quote", "rate", "source"], ["date", "base", "quote"],
            update_columns=["rate", "source"],
        )
        for day in days:
            conn.execute(upsert_fx, (day, chf_eur, "test"))
            for quote, rate in (("USD", chf_usd), ("GBP", chf_gbp)):
                conn.execute(upsert_pair, (day, "CHF", quote, rate, "test"))
        conn.commit()
    finally:
        conn.close()


def _category(client, name="Food"):
    meta = client.get("/api/meta").json()
    return next(c["id"] for c in meta["categories"] if c["name"] == name)


def _expense(client, name, amount, currency, day, category_id, **extra):
    r = client.post("/api/expenses", json={
        "name": name, "amount": amount, "currency": currency, "date": day,
        "category_id": category_id, **extra,
    })
    assert r.status_code == 201, r.text
    return r.json()


def _raw_expense(conn, name, amount, currency, day, chf, eur, category_id, rate=CHF_EUR):
    eid = conn.insert("expenses", {
        "name": name, "amount": amount, "currency": currency, "date": day,
        "fx_chf_eur": rate, "amount_chf": chf, "amount_eur": eur,
        "category_id": category_id,
    })
    allocation.rebuild(conn, [eid])
    conn.commit()
    return eid


# ------------------------------------------------------------- stats / buckets
def test_overview_generic_buckets_dual_and_single(logged_in):
    assert _put(logged_in, "CHF", "USD")["mode"] == "dual"
    _seed_rates(DAY)
    cat = _category(logged_in)
    _expense(logged_in, "CHF shop", 100, "CHF", DAY, cat)
    _expense(logged_in, "USD shop", 90, "USD", DAY, cat)
    assert logged_in.post("/api/income", json={
        "name": "USD salary", "amount": 1000, "currency": "USD", "date": DAY,
    }).status_code == 201
    conn = db.connect()
    try:
        _raw_expense(conn, "GBP shop", 50, "GBP", DAY, 100, 110, cat, rate=CHF_EUR)
    finally:
        conn.close()

    ov = logged_in.get("/api/stats/overview", params={
        "basis": "paid", "start": "2026-09", "end": "2026-09", "ccy": "USD",
    }).json()
    assert ov["ccy"] == "USD"
    assert ov["total"] == pytest.approx([270.0])
    assert ov["total_alt"] == pytest.approx([300.0])  # alt = CHF in dual display
    # Generic recorded-currency buckets: the GBP row is in neither.
    assert ov["paid_in_primary"] == pytest.approx([90.0])
    assert ov["paid_in_secondary"] == pytest.approx([90.0])
    # Legacy CHF/EUR buckets keep their old formula (every non-EUR row in CHF).
    assert ov["paid_in_chf"] == pytest.approx([270.0])
    assert ov["paid_in_eur"] == pytest.approx([0.0])
    assert ov["income"] == pytest.approx([1000.0])
    assert ov["savings"] == pytest.approx([730.0])

    assert _put(logged_in, "CHF", None)["mode"] == "single"
    single = logged_in.get("/api/stats/overview", params={
        "basis": "paid", "start": "2026-09", "end": "2026-09", "ccy": "CHF",
    }).json()
    assert single["total"] == pytest.approx([300.0])
    assert single["total_alt"] == pytest.approx(single["total"])  # alt == v
    assert single["paid_in_primary"] == pytest.approx([100.0])
    assert single["paid_in_secondary"] == pytest.approx([0.0])
    assert single["paid_in_chf"] == pytest.approx([300.0])
    # Old USD income converts in CHF at its stored historical canonical value.
    assert single["income"] == pytest.approx([1111.11], abs=0.01)


def test_single_mode_uses_historical_rate_not_latest(logged_in):
    assert _put(logged_in, "CHF", "EUR")["mode"] == "dual"
    _seed_rates("2026-03-10", chf_eur=1.20)
    cat = _category(logged_in)
    _expense(logged_in, "Old EUR", 120, "EUR", "2026-03-10", cat, fx_chf_eur=1.20)
    assert _put(logged_in, "CHF", None)["mode"] == "single"
    # A newer, very different rate must not rewrite the past.
    _seed_rates("2026-10-21", chf_eur=1.50)

    m = logged_in.get("/api/stats/month", params={
        "month": "2026-03", "basis": "paid", "ccy": "CHF",
    }).json()
    assert m["total"] == pytest.approx(100.0)
    assert m["total_alt"] == pytest.approx(100.0)
    ov = logged_in.get("/api/stats/overview", params={
        "basis": "paid", "start": "2026-03", "end": "2026-03", "ccy": "CHF",
    }).json()
    assert ov["total"] == pytest.approx([100.0])


def test_stats_unknown_or_disabled_currency_is_422(logged_in):
    assert logged_in.get("/api/stats/overview", params={"ccy": "USD"}).status_code == 422
    assert logged_in.get("/api/stats/overview", params={"ccy": "XXX"}).status_code == 422
    assert _put(logged_in, "CHF", "USD")
    assert logged_in.get("/api/stats/overview", params={"ccy": "GBP"}).status_code == 422
    assert logged_in.get("/api/stats/overview", params={"ccy": "USD"}).status_code == 200


# ---------------------------------------------------------------- expense list
def test_list_expenses_display_fields_and_sort(logged_in):
    assert _put(logged_in, "CHF", "USD")
    _seed_rates(DAY)
    cat = _category(logged_in)
    _expense(logged_in, "CHF shop", 100, "CHF", DAY, cat)
    _expense(logged_in, "USD shop", 120, "USD", DAY, cat)

    body = logged_in.get("/api/expenses", params={"ccy": "USD"}).json()
    by_name = {i["name"]: i for i in body["items"]}
    assert by_name["CHF shop"]["amount_display"] == pytest.approx(90.0)
    assert by_name["CHF shop"]["amount_alt"] == pytest.approx(100.0)
    assert by_name["USD shop"]["amount_display"] == pytest.approx(120.0)
    assert by_name["USD shop"]["amount_alt"] == pytest.approx(133.33, abs=0.01)
    assert body["sum_display"] == pytest.approx(210.0)
    assert body["sum_alt"] == pytest.approx(233.33, abs=0.01)
    # Legacy fields stay in CHF/EUR.
    assert body["sum_chf"] == pytest.approx(233.33, abs=0.01)
    assert body["sum_eur"] == pytest.approx(256.67, abs=0.01)

    ordered = logged_in.get("/api/expenses", params={
        "ccy": "USD", "sort": "amount", "dir": "desc",
    }).json()["items"]
    assert [i["amount_display"] for i in ordered] == sorted(
        [i["amount_display"] for i in ordered], reverse=True)
    assert ordered[0]["name"] == "USD shop"


def test_list_expenses_spread_period_fields_and_grouped_trips(logged_in):
    assert _put(logged_in, "CHF", "USD")
    _seed_rates("2026-09-30")
    cat = _category(logged_in)
    _expense(logged_in, "Cross month", 400, "CHF", "2026-09-30", cat,
             days=4, covers_from="2026-09-30")
    spread = logged_in.get("/api/expenses", params={
        "basis": "spread", "start": "2026-09-01", "end": "2026-09-30", "ccy": "USD",
    }).json()
    item = next(i for i in spread["items"] if i["name"] == "Cross month")
    assert item["period_amount_chf"] == pytest.approx(100.0)
    assert item["period_amount_display"] == pytest.approx(90.0)
    assert item["period_amount_alt"] == pytest.approx(100.0)
    assert spread["period_sum_display"] == pytest.approx(90.0)

    trip = logged_in.post("/api/trips", json={"name": "USD trip", "hometown": False})
    assert trip.status_code == 201, trip.text
    tid = trip.json()["id"]
    _expense(logged_in, "Trip CHF", 100, "CHF", DAY, cat, trip_id=tid)
    _expense(logged_in, "Trip USD", 90, "USD", DAY, cat, trip_id=tid)
    grouped = logged_in.get("/api/expenses", params={
        "ccy": "USD", "group_trips": "true", "limit": 100,
    }).json()
    row = next(i for i in grouped["items"] if i.get("trip_id") == tid)
    assert row["kind"] == "trip" and row["count"] == 2
    assert row["amount_display"] == pytest.approx(180.0)
    assert row["amount_alt"] == pytest.approx(200.0)
    assert row["amount_chf"] == pytest.approx(200.0)

    trips = logged_in.get("/api/stats/trips", params={"ccy": "USD"}).json()
    trip_row = next(t for t in trips["trips"] if t["id"] == tid)
    assert trips["ccy"] == "USD"
    assert trip_row["value"] == pytest.approx(180.0)
    assert trip_row["alt"] == pytest.approx(200.0)

    cmp = logged_in.get("/api/stats/compare", params={
        "basis": "paid", "ccy": "USD",
        "a_start": "2026-09", "a_end": "2026-09",
        "b_start": "2026-08", "b_end": "2026-08",
    }).json()
    assert cmp["ccy"] == "USD"
    assert cmp["drilldown"]["amount_field"] == "period_amount_display"


def test_cards_and_statement_reconciliation_in_usd(logged_in):
    assert _put(logged_in, "CHF", "USD")
    _seed_rates(DAY)
    cat = _category(logged_in)
    pm = logged_in.post("/api/payment_methods", json={
        "name": "USD card", "is_card": True, "cycle_day": 1, "currency": "USD",
    })
    assert pm.status_code == 201, pm.text
    pm_id = pm.json()["id"]
    _expense(logged_in, "Card shop", 90, "USD", DAY, cat, payment_method_id=pm_id)

    cards = logged_in.get("/api/stats/cards", params={
        "start": "2026-09", "end": "2026-09", "ccy": "USD",
    }).json()
    assert cards["ccy"] == "USD"
    row = next(r for r in cards["rows"] if r["month"] == "2026-09")
    assert row["methods"]["USD card"] == pytest.approx(90.0)

    rec = logged_in.get("/api/statements").json()
    card = next(c for c in rec["cards"] if c["id"] == pm_id)
    period = next(p for p in card["periods"] if p["period"] == "2026-09")
    assert card["currency"] == "USD"
    assert period["recorded"] == pytest.approx(90.0)
    assert period["count"] == 1


def test_currency_config_check(logged_in):
    assert not any(c["kind"] == "currency_config" for c in logged_in.get("/api/checks").json())
    conn = db.connect()
    try:
        conn.execute("INSERT INTO settings(key, value) VALUES ('currency_primary', 'XXX') "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value")
        conn.commit()
    finally:
        conn.close()
    checks = logged_in.get("/api/checks").json()
    assert any(c["kind"] == "currency_config" for c in checks)


# ------------------------------------------------------- fixed / insights / report
def test_fixed_insights_and_report_in_usd(logged_in):
    assert _put(logged_in, "CHF", "USD")
    cat = _category(logged_in, "Rent")
    days = ("2026-06-10", "2026-07-10", "2026-08-10", "2026-09-10")
    _seed_rates(*days)
    for day in days:
        _expense(logged_in, "Regular rent", 100, "CHF", day, cat)

    fixed = logged_in.get("/api/fixed", params={"ccy": "USD"}).json()
    item = next(i for i in fixed["items"] if i["name"] == "Regular rent")
    assert item["typical"] == pytest.approx(90.0)
    assert item["monthly"] == pytest.approx(88.37, abs=0.02)

    shop = logged_in.get("/api/stats/shop", params={"name": "Regular rent", "ccy": "USD"}).json()
    assert shop["ccy"] == "USD"
    assert shop["total"] == pytest.approx(360.0)
    assert shop["count"] == 4

    forecast = logged_in.get("/api/stats/forecast", params={"ccy": "USD"}).json()
    assert forecast["ccy"] == "USD"
    assert forecast["fixed_monthly"] == pytest.approx(88.37, abs=0.02)
    assert logged_in.get("/api/alerts", params={"ccy": "USD"}).status_code == 200

    report = logged_in.get("/api/report", params={"month": "2026-09", "ccy": "USD"})
    assert report.status_code == 200
    assert "amounts in USD" in report.text
    assert "90 USD of regular payments" in report.text


# --------------------------------------------------- budgets / goals / income
def test_single_mode_defaults_and_disabled_currency_validation(logged_in):
    assert _put(logged_in, "USD", None)["mode"] == "single"
    _seed_rates(DAY)
    cat = _category(logged_in)

    other_cat = next(c["id"] for c in logged_in.get("/api/meta").json()["categories"]
                     if c["id"] != cat)
    budgets = logged_in.put("/api/budgets", json={
        "total": {"amount": 1000},
        "categories": [{"category_id": cat, "amount": 100}],
    })
    assert budgets.status_code == 200, budgets.text
    b = budgets.json()
    assert b["ccy"] == "USD"
    assert b["total"]["currency"] == "USD"
    assert next(c for c in b["categories"] if c["category_id"] == cat)["currency"] == "USD"

    goal = logged_in.post("/api/goals", json={"name": "USD goal", "target": 500})
    assert goal.status_code == 201, goal.text
    gid = goal.json()["id"]
    goals = logged_in.get("/api/goals", params={"ccy": "USD"}).json()
    g = next(x for x in goals if x["id"] == gid)
    assert g["currency"] == "USD" and g["target_display"] == pytest.approx(500.0)

    income = logged_in.post("/api/income", json={"name": "Salary", "amount": 1000, "date": DAY})
    assert income.status_code == 201, income.text
    inc = income.json()
    assert inc["currency"] == "USD"
    assert inc["amount_chf"] == pytest.approx(1111.11, abs=0.01)
    listed = logged_in.get("/api/income", params={"ccy": "USD"}).json()["items"]
    displayed = next(x for x in listed if x["id"] == inc["id"])
    assert displayed["amount_display"] == pytest.approx(1000.0)
    assert displayed["amount_alt"] == pytest.approx(1000.0)  # single mode: alt == value

    # Disabling USD rejects new rows but lets the existing goal keep its currency.
    assert _put(logged_in, "CHF", None)["mode"] == "single"
    for payload in (
        {"name": "USD goal 2", "target": 10, "currency": "USD"},
    ):
        assert logged_in.post("/api/goals", json=payload).status_code == 422
    assert logged_in.post("/api/income", json={
        "name": "USD salary", "amount": 10, "currency": "USD", "date": DAY,
    }).status_code == 422
    assert logged_in.put("/api/budgets", json={
        "total": None,
        "categories": [{"category_id": other_cat, "amount": 100, "currency": "USD"}],
    }).status_code == 422
    # The existing USD line may keep its now-disabled currency.
    keep_budget = logged_in.put("/api/budgets", json={
        "total": {"amount": 1000, "currency": "USD"},
        "categories": [{"category_id": cat, "amount": 100, "currency": "USD"}],
    })
    assert keep_budget.status_code == 200, keep_budget.text
    keep = logged_in.put(f"/api/goals/{gid}", json={"name": "USD goal", "target": 500})
    assert keep.status_code == 200, keep.text
    goals = logged_in.get("/api/goals", params={"ccy": "CHF"}).json()
    assert next(x for x in goals if x["id"] == gid)["currency"] == "USD"

    # Omitted currency now means the new primary.
    new_goal = logged_in.post("/api/goals", json={"name": "CHF goal", "target": 100})
    assert new_goal.status_code == 201, new_goal.text
    assert next(x for x in logged_in.get("/api/goals", params={"ccy": "CHF"}).json()
                if x["id"] == new_goal.json()["id"])["currency"] == "CHF"


# --------------------------------------------------------------------- fuel
def test_fuel_display_usd_default_primary_and_csv_roundtrip(logged_in):
    assert _put(logged_in, "CHF", "USD")
    _seed_rates(DAY)
    fill = logged_in.post("/api/gas", json={
        "date": DAY, "odometer": 1000, "liters": 50, "price_per_liter": 1.8,
        "currency": "USD",
    })
    assert fill.status_code == 201, fill.text
    row = fill.json()
    assert row["total_price"] == pytest.approx(90.0)
    assert row["total_chf"] == pytest.approx(100.0)
    assert row["total_eur"] == pytest.approx(110.0)

    data = logged_in.get("/api/gas", params={"ccy": "USD"}).json()
    assert data["ccy"] == "USD"
    assert data["fillups"][0]["value"] == pytest.approx(90.0)
    assert data["summary"]["total_spent"] == pytest.approx(90.0)

    exported = logged_in.get("/api/gas/export.csv")
    assert exported.status_code == 200
    assert "CHF price" in exported.text and "EUR price" in exported.text
    assert "100.00" in exported.text and "110.00" in exported.text
    rep = logged_in.post("/api/gas/import", files={"file": ("fuel.csv", exported.content, "text/csv")},
                         data={"mode": "replace", "dry_run": "false"})
    assert rep.status_code == 200, rep.text
    assert not rep.json()["errors"]
    assert rep.json()["imported"] == 1

    # Disabled currency is rejected with a clear message.
    assert _put(logged_in, "CHF", None)
    disabled = logged_in.post("/api/gas", json={
        "date": DAY, "odometer": 2000, "liters": 40, "price_per_liter": 1.5,
        "currency": "USD",
    })
    assert disabled.status_code == 422 and "not enabled" in disabled.text

    # In single-currency mode an omitted currency is the primary.
    assert _put(logged_in, "USD", None)
    default = logged_in.post("/api/gas", json={
        "date": DAY, "odometer": 3000, "liters": 40, "price_per_liter": 1.5,
    })
    assert default.status_code == 201, default.text
    assert default.json()["currency"] == "USD"


# ------------------------------------------------------------ expenses CSV
def test_expenses_csv_generic_import_export_and_validation(logged_in):
    assert _put(logged_in, "CHF", "USD")
    _seed_rates(DAY)
    text = (
        "Name,Amount,Category,Currency,Date,Notes\n"
        f"USD import,90,Food,USD,{DAY},hello\n"
    )
    rep = logged_in.post("/api/import", files={"file": ("e.csv", text.encode(), "text/csv")},
                         data={"mode": "append", "dry_run": "false"})
    assert rep.status_code == 200, rep.text
    body = rep.json()
    assert not body["errors"] and body["imported"] == 1
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM expenses WHERE name = 'USD import'").fetchone()
        assert row["currency"] == "USD"
        assert row["amount_chf"] == pytest.approx(100.0, abs=0.01)
        assert row["amount_eur"] == pytest.approx(110.0, abs=0.01)
    finally:
        conn.close()

    exported = logged_in.get("/api/export.csv")
    assert "USD import" in exported.text and "USD" in exported.text
    dry = logged_in.post("/api/import", files={"file": ("e.csv", exported.content, "text/csv")},
                         data={"mode": "append", "dry_run": "true"})
    assert dry.status_code == 200 and not dry.json()["errors"]

    # Disabled/unsupported rows produce per-row errors while the valid row imports.
    assert _put(logged_in, "CHF", None)
    mixed = (
        "Name,Amount,Category,Currency,Date\n"
        f"CHF ok,10,Food,CHF,{DAY}\n"
        f"USD disabled,20,Food,USD,{DAY}\n"
        f"XXX bad,30,Food,XXX,{DAY}\n"
    )
    mixed_rep = logged_in.post("/api/import", files={"file": ("e.csv", mixed.encode(), "text/csv")},
                               data={"mode": "append", "dry_run": "false"}).json()
    assert mixed_rep["imported"] == 1
    assert any("not enabled" in e for e in mixed_rep["errors"])
    assert any("not supported" in e for e in mixed_rep["errors"])


# --------------------------------------------------------- no per-row FX
def test_stats_do_not_fetch_per_row(logged_in, monkeypatch):
    assert _put(logged_in, "CHF", "USD")
    days = ["2026-09-01", "2026-09-05", "2026-09-10", "2026-09-15", "2026-09-20"]
    _seed_rates(*days)
    cat = _category(logged_in)
    for i, day in enumerate(days):
        _expense(logged_in, f"Shop {i}", 10 + i, "CHF", day, cat)
        _expense(logged_in, f"USD shop {i}", 9 + i, "USD", day, cat)

    calls = {"range": 0, "pair": 0}

    def fake_range(*args, **kwargs):
        calls["range"] += 1
        return 0

    def fake_pair(*args, **kwargs):
        calls["pair"] += 1
        return 0

    def boom(*args, **kwargs):
        raise AssertionError("per-row network FX call")

    monkeypatch.setattr(fx, "prefetch_range", fake_range)
    monkeypatch.setattr(fx, "prefetch_pair_range", fake_pair)
    monkeypatch.setattr(fx, "_fetch_series_quotes", boom)
    monkeypatch.setattr(fx, "_fetch_pair", boom)

    r = logged_in.get("/api/stats/overview", params={
        "basis": "paid", "start": "2026-09", "end": "2026-09", "ccy": "USD",
    })
    assert r.status_code == 200, r.text
    # One prefetch for the whole range (CHF/EUR series) and one for USD.
    assert calls["range"] <= 1
    assert calls["pair"] <= 1
