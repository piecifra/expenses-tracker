"""P6.8-B: read surfaces keep original amounts and expose unavailable FX.

Every converted field is NULL (never 0 or 1:1) when its rate is missing, the
row carries ``<field>_unavailable`` + ``fx_missing``, aggregates exclude the
row, and the response reports ``fx_unavailable``.  Valid-rate numbers must
stay exactly as they were before P6.8.
"""
from __future__ import annotations

import csv
import io

import pytest

from app import allocation, db, fxmeta, gas, stats
from app.importer import export_income_csv

DAY = "2026-09-15"
CHF_EUR = 1.10
CHF_USD = 0.90


# ------------------------------------------------------------------ helpers
def _put(client, primary="CHF", secondary="USD"):
    r = client.put(
        "/api/settings/currencies", json={"primary": primary, "secondary": secondary}
    )
    assert r.status_code == 200, r.text
    return r.json()


def _seed_canonical(*days: str, chf_eur=CHF_EUR):
    """Seed only the CHF/EUR rate; generic pairs stay unavailable."""
    conn = db.connect()
    try:
        upsert_fx = conn.dialect.upsert(
            "fx_rates", ["date", "chf_eur", "source"], ["date"],
            update_columns=["chf_eur", "source"],
        )
        for day in days:
            conn.execute(upsert_fx, (day, chf_eur, "test"))
        conn.commit()
    finally:
        conn.close()


def _seed_rates(*days: str, chf_eur=CHF_EUR, chf_usd=CHF_USD):
    conn = db.connect()
    try:
        upsert_fx = conn.dialect.upsert(
            "fx_rates", ["date", "chf_eur", "source"], ["date"],
            update_columns=["chf_eur", "source"],
        )
        upsert_pair = conn.dialect.upsert(
            "fx_rates_ccy", ["date", "base", "quote", "rate", "source"],
            ["date", "base", "quote"], update_columns=["rate", "source"],
        )
        for day in days:
            conn.execute(upsert_fx, (day, chf_eur, "test"))
            conn.execute(upsert_pair, (day, "CHF", "USD", chf_usd, "test"))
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


def _raw_expense(conn, name, amount, currency, day, chf, eur, category_id,
                rate=None, **extra):
    """Insert a row directly, e.g. a currency with no rate at all."""
    values = {
        "name": name, "amount": amount, "currency": currency, "date": day,
        "fx_chf_eur": rate, "amount_chf": chf, "amount_eur": eur,
        "category_id": category_id, **extra,
    }
    eid = conn.insert("expenses", values)
    allocation.rebuild(conn, [eid])
    conn.commit()
    return eid


def _raw_income(conn, name, amount, currency, day, chf, eur, rate=None):
    iid = conn.insert("income", {
        "name": name, "amount": amount, "currency": currency, "date": day,
        "fx_chf_eur": rate, "amount_chf": chf, "amount_eur": eur,
    })
    conn.commit()
    return iid


def _row(body, name):
    return next(i for i in body["items"] if i["name"] == name)


def test_tracked_dict_income_reaches_response_summary(conn):
    """TrackedDict is a dict subclass; its attached collector must win first."""
    _raw_income(conn, "GBP invoice", 500, "GBP", DAY, None, None)
    income = stats.income_by_month(conn, DAY, DAY, "CHF")
    assert income == {}
    merged = fxmeta.Unavailable()
    merged.merge(income)
    assert merged.summary() == {
        "count": 1,
        "rows": [{
            "kind": "income", "id": 1, "name": "GBP invoice",
            "amount": 500, "currency": "GBP", "date": DAY,
        }],
    }


# ------------------------------------------------------------- expense list
def test_list_paid_spread_and_grouped_trips_missing_rate(logged_in):
    assert _put(logged_in)
    _seed_rates(DAY)
    cat = _category(logged_in)
    _expense(logged_in, "USD shop", 90, "USD", DAY, cat)
    conn = db.connect()
    try:
        _raw_expense(conn, "GBP hotel", 50, "GBP", DAY, None, None, cat)
        trip = logged_in.post("/api/trips", json={"name": "Mixed trip", "hometown": False}).json()
        _expense(logged_in, "Trip USD", 90, "USD", DAY, cat, trip_id=trip["id"])
        _raw_expense(conn, "Trip GBP", 50, "GBP", DAY, None, None, cat, trip_id=trip["id"])
        empty_trip = logged_in.post("/api/trips", json={"name": "No rates", "hometown": False}).json()
        _raw_expense(conn, "Only GBP", 50, "GBP", DAY, None, None, cat, trip_id=empty_trip["id"])
    finally:
        conn.close()

    body = logged_in.get("/api/expenses", params={"ccy": "USD", "basis": "paid"}).json()
    valid = _row(body, "USD shop")
    assert valid["amount_display"] == pytest.approx(90.0)
    assert valid["amount_alt"] == pytest.approx(100.0)
    missing = _row(body, "GBP hotel")
    assert missing["amount"] == 50 and missing["currency"] == "GBP"
    assert missing["amount_display"] is None
    assert missing["amount_display_unavailable"] is True
    assert missing["amount_alt"] is None
    assert missing["amount_alt_unavailable"] is True
    assert missing["fx_missing"] == {"base": "GBP", "quote": "CHF", "date": DAY}
    # The two USD rows still count; the three GBP rows are excluded.
    assert body["sum_display"] == pytest.approx(180.0)
    assert body["sum_alt"] == pytest.approx(200.0)
    assert body["fx_unavailable"]["count"] == 3
    assert {r["name"] for r in body["fx_unavailable"]["rows"]} == {
        "GBP hotel", "Trip GBP", "Only GBP",
    }
    assert {
        (r["kind"], r["id"], r["name"], r["amount"], r["currency"], r["date"])
        for r in body["fx_unavailable"]["rows"]
    } == {
        ("expense", missing["id"], "GBP hotel", 50, "GBP", DAY),
        ("expense", missing["id"] + 2, "Trip GBP", 50, "GBP", DAY),
        ("expense", missing["id"] + 3, "Only GBP", 50, "GBP", DAY),
    }

    # None sorts last in both directions, never raises.
    for direction in ("asc", "desc"):
        ordered = logged_in.get("/api/expenses", params={
            "ccy": "USD", "basis": "paid", "sort": "amount", "dir": direction,
        }).json()["items"]
        assert {r["name"] for r in ordered[-3:]} == {"GBP hotel", "Trip GBP", "Only GBP"}

    # Spread rows: the unavailable allocation stays visible but contributes nothing.
    conn = db.connect()
    try:
        _expense(logged_in, "Spread CHF", 400, "CHF", DAY, cat, days=4, covers_from=DAY)
        _raw_expense(conn, "Spread GBP", 400, "GBP", DAY, None, None, cat,
                     days=4, covers_from=DAY)
    finally:
        conn.close()
    spread = logged_in.get("/api/expenses", params={
        "ccy": "USD", "basis": "spread", "start": DAY, "end": DAY, "q": "Spread",
    }).json()
    valid_spread = _row(spread, "Spread CHF")
    assert valid_spread["period_amount_display"] == pytest.approx(90.0)
    assert valid_spread["period_amount_alt"] == pytest.approx(100.0)
    missing_spread = _row(spread, "Spread GBP")
    assert missing_spread["period_amount_display"] is None
    assert missing_spread["period_amount_display_unavailable"] is True
    assert missing_spread["period_amount_alt"] is None
    assert missing_spread["period_amount_alt_unavailable"] is True
    assert spread["period_sum_display"] == pytest.approx(90.0)
    assert spread["fx_unavailable"]["count"] >= 1

    grouped = logged_in.get("/api/expenses", params={
        "ccy": "USD", "group_trips": "true", "limit": 100,
    }).json()
    mixed = next(r for r in grouped["items"] if r.get("trip_id") == trip["id"])
    assert mixed["kind"] == "trip" and mixed["count"] == 2
    assert mixed["amount_display"] == pytest.approx(90.0)
    assert mixed["amount_alt"] == pytest.approx(100.0)
    assert mixed["amount_chf"] == pytest.approx(100.0)
    assert mixed["amount_eur"] == pytest.approx(110.0)
    assert mixed["incomplete"] is True
    assert mixed["fx_unavailable_count"] == 1
    assert mixed["fx_missing"] == {"base": "GBP", "quote": "CHF", "date": DAY}

    empty = next(r for r in grouped["items"] if r.get("trip_id") == empty_trip["id"])
    assert empty["amount_display"] is None
    assert empty["amount_display_unavailable"] is True
    assert empty["amount_alt"] is None
    assert empty["amount_alt_unavailable"] is True
    assert empty["amount_chf"] is None
    assert empty["amount_eur"] is None
    assert empty["incomplete"] is True


# ------------------------------------------------------------- stats surfaces
def test_stats_aggregates_exclude_missing_rows(logged_in):
    assert _put(logged_in)
    _seed_rates(DAY)
    cat = _category(logged_in)
    pm = logged_in.post("/api/payment_methods", json={
        "name": "Card", "is_card": True, "cycle_day": 1, "currency": "USD",
    }).json()
    trip = logged_in.post("/api/trips", json={"name": "Trip", "hometown": False}).json()
    _expense(logged_in, "USD shop", 90, "USD", DAY, cat,
             payment_method_id=pm["id"], trip_id=trip["id"])
    conn = db.connect()
    try:
        _raw_expense(conn, "GBP shop", 50, "GBP", DAY, None, None, cat,
                     payment_method_id=pm["id"], trip_id=trip["id"])
    finally:
        conn.close()

    ov = logged_in.get("/api/stats/overview", params={
        "basis": "paid", "start": "2026-09", "end": "2026-09", "ccy": "USD",
    }).json()
    assert ov["total"] == pytest.approx([90.0])
    assert ov["total_alt"] == pytest.approx([100.0])
    assert ov["fx_unavailable"]["count"] == 1
    assert ov["fx_unavailable"]["rows"][0]["name"] == "GBP shop"

    cmp = logged_in.get("/api/stats/compare", params={
        "basis": "paid", "ccy": "USD",
        "a_start": "2026-09", "a_end": "2026-09",
        "b_start": "2026-08", "b_end": "2026-08",
    }).json()
    assert cmp["kpis"]["a"]["total"] == pytest.approx(90.0)
    assert cmp["fx_unavailable"]["count"] == 1

    month = logged_in.get("/api/stats/month", params={
        "month": "2026-09", "basis": "paid", "ccy": "USD",
    }).json()
    assert month["total"] == pytest.approx(90.0)
    assert month["fx_unavailable"]["count"] == 1

    cards = logged_in.get("/api/stats/cards", params={
        "start": "2026-09", "end": "2026-09", "ccy": "USD",
    }).json()
    card_row = next(r for r in cards["rows"] if r["month"] == "2026-09")
    assert card_row["methods"]["Card"] == pytest.approx(90.0)
    assert cards["fx_unavailable"]["count"] == 1

    trips = logged_in.get("/api/stats/trips", params={"ccy": "USD"}).json()
    trip_row = next(t for t in trips["trips"] if t["id"] == trip["id"])
    assert trip_row["value"] == pytest.approx(90.0)
    assert trip_row["alt"] == pytest.approx(100.0)
    assert trip_row["incomplete"] is True
    assert trip_row["fx_unavailable_count"] == 1
    assert trips["fx_unavailable"]["count"] == 1

    shop = logged_in.get("/api/stats/shop", params={"name": "GBP shop", "ccy": "CHF"}).json()
    assert shop["total"] is None
    assert shop["total_unavailable"] is True
    assert shop["fx_unavailable"]["count"] >= 1
    assert shop["recent"][0]["v"] is None

    forecast = logged_in.get("/api/stats/forecast", params={"ccy": "CHF"}).json()
    assert forecast["fx_unavailable"]["count"] >= 1
    alerts = logged_in.get("/api/alerts", params={"ccy": "CHF"})
    assert alerts.status_code == 200


def test_missing_secondary_does_not_drop_primary_totals(logged_in):
    assert _put(logged_in, primary="CHF", secondary="USD")
    _seed_canonical(DAY)  # CHF -> USD is still unavailable
    cat = _category(logged_in)
    _expense(logged_in, "CHF shop", 100, "CHF", DAY, cat)

    body = logged_in.get("/api/expenses", params={"ccy": "CHF", "basis": "paid"}).json()
    row = _row(body, "CHF shop")
    assert row["amount_display"] == pytest.approx(100.0)
    assert row["amount_alt"] is None
    assert row["amount_alt_unavailable"] is True
    assert row["fx_missing"] == {"base": "CHF", "quote": "USD", "date": DAY}
    assert body["sum_display"] == pytest.approx(100.0)
    # A display-valid row is not excluded just because its alternate is not.
    assert body["fx_unavailable"]["count"] == 0

    ov = logged_in.get("/api/stats/overview", params={
        "basis": "paid", "start": "2026-09", "end": "2026-09", "ccy": "CHF",
    }).json()
    assert ov["total"] == pytest.approx([100.0])
    assert ov["fx_unavailable"]["count"] == 0


# ------------------------------------------------------- budgets and goals
def test_budgets_and_goals_unavailable_limit(logged_in):
    assert _put(logged_in)  # no rates seeded: USD cannot be converted
    cat = _category(logged_in)
    r = logged_in.put("/api/budgets", json={
        "total": {"amount": 1000, "currency": "USD"},
        "categories": [{"category_id": cat, "amount": 100, "currency": "USD"}],
    })
    assert r.status_code == 200, r.text
    _expense(logged_in, "CHF lunch", 20, "CHF", DAY, cat)

    month = logged_in.get("/api/stats/month", params={
        "month": "2026-09", "basis": "paid", "ccy": "CHF",
    }).json()
    budget = next(b for b in month["budgets"] if b["category_id"] == cat)
    assert budget["budget"] is None and budget["budget_unavailable"] is True
    assert budget["budget_fx_missing"] == {"base": "USD", "quote": "CHF", "date": "2026-10-21"}
    assert budget["fx_missing"] == {"base": "USD", "quote": "CHF", "date": "2026-10-21"}
    assert budget["spent"] == pytest.approx(20.0)
    assert budget["left"] is None and budget["left_unavailable"] is True
    assert budget["status"] == "unavailable"
    total = month["budget_total"]
    assert total["budget"] is None and total["budget_unavailable"] is True
    assert total["left"] is None and total["status"] == "unavailable"
    assert total["fx_missing"] == {"base": "USD", "quote": "CHF", "date": "2026-10-21"}
    assert any(r["kind"] == "budget" for r in month["fx_unavailable"]["rows"])

    gid = logged_in.post("/api/goals", json={
        "name": "USD goal", "target": 500, "currency": "USD",
    }).json()["id"]
    assert logged_in.post(f"/api/goals/{gid}/contributions", json={
        "date": DAY, "amount": 100,
    }).status_code == 201
    chf_gid = logged_in.post("/api/goals", json={
        "name": "CHF goal", "target": 100, "currency": "CHF",
    }).json()["id"]
    goals = logged_in.get("/api/goals", params={"ccy": "CHF"}).json()
    goal = next(g for g in goals if g["id"] == gid)
    assert goal["target_display"] is None
    assert goal["target_display_unavailable"] is True
    assert goal["saved_display"] is None
    assert goal["saved_display_unavailable"] is True
    assert goal["fx_missing"] == {"base": "USD", "quote": "CHF", "date": "2026-10-21"}
    assert goal["fx_unavailable"]["count"] == 1
    assert goal["fx_unavailable"]["rows"][0]["kind"] == "goal"
    chf_goal = next(g for g in goals if g["id"] == chf_gid)
    assert chf_goal["target_display"] == pytest.approx(100.0)
    assert "target_display_unavailable" not in chf_goal


# ------------------------------------------------------------------- income
def test_income_list_missing_rate_fields_and_summary(logged_in):
    assert _put(logged_in)
    _seed_rates(DAY)
    conn = db.connect()
    try:
        _raw_income(conn, "GBP invoice", 500, "GBP", DAY, None, None)
    finally:
        conn.close()
    r = logged_in.post("/api/income", json={
        "name": "CHF salary", "amount": 100, "currency": "CHF", "date": DAY,
    })
    assert r.status_code == 201, r.text

    body = logged_in.get("/api/income", params={"ccy": "USD"}).json()
    valid = next(i for i in body["items"] if i["name"] == "CHF salary")
    assert valid["amount_display"] == pytest.approx(90.0)
    assert valid["amount_alt"] == pytest.approx(100.0)
    missing = next(i for i in body["items"] if i["name"] == "GBP invoice")
    assert missing["amount"] == 500 and missing["currency"] == "GBP"
    assert missing["amount_display"] is None
    assert missing["amount_display_unavailable"] is True
    assert missing["amount_alt"] is None
    assert missing["amount_alt_unavailable"] is True
    assert missing["fx_missing"] == {"base": "GBP", "quote": "CHF", "date": DAY}
    assert body["fx_unavailable"]["count"] == 1
    assert body["fx_unavailable"]["rows"][0]["kind"] == "income"
    assert body["fx_unavailable"]["rows"][0]["name"] == "GBP invoice"

    # The stats month merges income_by_month's TrackedDict; the attached
    # collector must survive the dict-subclass branch.
    month = logged_in.get("/api/stats/month", params={
        "month": "2026-09", "basis": "paid", "ccy": "USD",
    }).json()
    assert any(r["kind"] == "income" and r["name"] == "GBP invoice"
               for r in month["fx_unavailable"]["rows"])


# --------------------------------------------------------------------- fixed
def test_fixed_costs_unavailable_typical_monthly_and_total(logged_in):
    assert _put(logged_in)  # no rates: USD canonical values stay NULL
    cat = _category(logged_in, "Rent")
    for day in ("2026-07-10", "2026-08-10", "2026-09-10", "2026-10-10"):
        _expense(logged_in, "Regular USD", 100, "USD", day, cat)

    fixed = logged_in.get("/api/fixed", params={"ccy": "CHF"}).json()
    item = next(i for i in fixed["items"] if i["name"] == "Regular USD")
    assert item["typical"] is None and item["typical_unavailable"] is True
    assert item["monthly"] is None and item["monthly_unavailable"] is True
    assert item["fx_missing"] == {"base": "USD", "quote": "CHF", "date": "2026-07-10"}
    assert item["incomplete"] is True
    assert fixed["monthly_total"] is None
    assert fixed["monthly_total_unavailable"] is True
    assert fixed["fx_unavailable"]["count"] == 4


# ---------------------------------------------------------------------- fuel
def test_fuel_compute_and_csv_missing_rate(logged_in):
    assert _put(logged_in)  # no rates
    r = logged_in.post("/api/gas", json={
        "date": DAY, "odometer": 1000, "liters": 40,
        "price_per_liter": 1.8, "currency": "USD",
    })
    assert r.status_code == 201, r.text

    data = logged_in.get("/api/gas", params={"ccy": "CHF"}).json()
    row = data["fillups"][0]
    assert row["total_price"] == pytest.approx(72.0)
    assert row["currency"] == "USD"
    assert row["value"] is None and row["value_unavailable"] is True
    assert row["ppl_display"] is None and row["ppl_display_unavailable"] is True
    assert row["fx_missing"] == {"base": "USD", "quote": "CHF", "date": DAY}
    assert data["summary"]["total_spent"] is None
    assert data["summary"]["total_spent_unavailable"] is True
    assert data["fx_unavailable"]["count"] == 1
    assert data["fx_unavailable"]["rows"][0]["kind"] == "fuel"
    month = next(m for m in data["monthly"] if m["month"] == "2026-09")
    assert month["spent"] is None and month["spent_unavailable"] is True

    # A valid CHF fill-up in another month is still counted; the USD row is not.
    _seed_canonical("2026-08-10")
    assert logged_in.post("/api/gas", json={
        "date": "2026-08-10", "odometer": 500, "liters": 25,
        "price_per_liter": 2.0, "currency": "CHF",
    }).status_code == 201
    data = logged_in.get("/api/gas", params={"ccy": "CHF"}).json()
    assert data["summary"]["total_spent"] == pytest.approx(50.0)
    assert data["summary"]["total_liters"] == pytest.approx(65.0)
    # USD's 40 litres are absent from the price denominator; only the valid
    # CHF 25 L / 50 CHF fill-up determines the average.
    assert data["summary"]["avg_price_per_liter"] == pytest.approx(2.0)
    assert data["fx_unavailable"]["count"] == 1

    exported = logged_in.get("/api/gas/export.csv")
    assert exported.status_code == 200
    rows = list(csv.reader(io.StringIO(exported.text)))
    assert rows[0][-1] == "FX Status"
    usd = next(r for r in rows[1:] if r[5] == "USD")
    chf = next(r for r in rows[1:] if r[5] == "CHF")
    assert usd[9] == "" and usd[10] == "" and usd[11] == "unavailable"
    assert chf[9] == "50.00" and chf[10] == "55.00" and chf[11] == "ok"


# -------------------------------------------------------------------- report
def test_report_shows_dash_and_excluded_note(logged_in):
    assert _put(logged_in)  # no rates
    cat = _category(logged_in)
    _expense(logged_in, "CHF shop", 100, "CHF", DAY, cat)
    _expense(logged_in, "USD shop", 90, "USD", DAY, cat)
    assert logged_in.put("/api/budgets", json={
        "total": None,
        "categories": [{"category_id": cat, "amount": 100, "currency": "USD"}],
    }).status_code == 200

    r = logged_in.get("/api/report", params={"month": "2026-09", "ccy": "CHF"})
    assert r.status_code == 200, r.text
    assert "2 amount(s) excluded — exchange rate unavailable" in r.text
    assert "–" in r.text
    assert "CHF shop" in r.text
    # The unavailable row appears only in the warning list, not as a 1:1 payment.
    assert "<td>USD shop</td>" not in r.text
    assert "USD shop" in r.text


# ---------------------------------------------------------------------- CSV
def test_expense_csv_export_and_reimport_with_fx_status(logged_in):
    assert _put(logged_in)  # no generic rates
    _seed_canonical(DAY)
    cat = _category(logged_in)
    _expense(logged_in, "CHF shop", 100, "CHF", DAY, cat)
    _expense(logged_in, "USD shop", 90, "USD", DAY, cat)

    exported = logged_in.get("/api/export.csv")
    assert exported.status_code == 200
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert list(rows[0])[-1] == "FX Status"
    usd = next(r for r in rows if r["Name"] == "USD shop")
    assert usd["Amount"] == "90.00" and usd["Currency"] == "USD"
    assert usd["CHFEUR"] == "" and usd["CHF Price"] == "" and usd["EUR Price"] == ""
    assert usd["FX Status"] == "unavailable"
    chf = next(r for r in rows if r["Name"] == "CHF shop")
    assert chf["CHF Price"] == "100.00" and chf["EUR Price"] == "110.00"
    assert chf["FX Status"] == "ok"

    # The informational column is accepted (ignored) by the importer.
    rep = logged_in.post(
        "/api/import", files={"file": ("export.csv", exported.content, "text/csv")},
        data={"mode": "replace", "dry_run": "false"},
    )
    assert rep.status_code == 200, rep.text
    body = rep.json()
    assert not body["errors"]
    assert body["imported"] == 2
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT amount, currency, amount_chf, amount_eur FROM expenses WHERE name = 'USD shop'"
        ).fetchone()
        assert tuple(row) == (90, "USD", None, None)
    finally:
        conn.close()


def test_income_csv_export_empty_converted_cells(conn):
    _raw_income(conn, "USD invoice", 500, "USD", DAY, None, None)
    _raw_income(conn, "CHF invoice", 100, "CHF", DAY, 100, 110, rate=CHF_EUR)
    rows = list(csv.DictReader(io.StringIO(export_income_csv(conn))))
    assert list(rows[0])[-1] == "FX Status"
    usd = next(r for r in rows if r["Name"] == "USD invoice")
    assert usd["Amount"] == "500.00" and usd["Currency"] == "USD"
    assert usd["CHFEUR"] == "" and usd["CHF"] == "" and usd["EUR"] == ""
    assert usd["FX Status"] == "unavailable"
    chf = next(r for r in rows if r["Name"] == "CHF invoice")
    assert chf["CHF"] == "100.00" and chf["EUR"] == "110.00"
    assert chf["FX Status"] == "ok"