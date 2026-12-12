"""Q2 comparison endpoint: canonical parity, waterfall, per-day maths and drill-down population."""
import pytest
from app import allocation, db, stats
from app.importer import import_csv

from .conftest import FIXTURE


def _sept(conn):
    rep = import_csv(conn, FIXTURE.read_bytes(), mode="replace", dry_run=False)
    assert not rep.errors
    return rep


def _cat(conn, name):
    return conn.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()[0]


def _expense(conn, name, amount, day, category, *, currency="CHF", rate=1.07,
             days=None, covers_from=None, trip_id=None, home_trip=0):
    chf, eur = (amount, round(amount * rate, 4)) if currency == "CHF" else (round(amount / rate, 4), amount)
    eid = conn.insert("expenses", {
        "name": name, "amount": amount, "currency": currency, "date": day,
        "fx_chf_eur": rate, "amount_chf": chf, "amount_eur": eur,
        "category_id": _cat(conn, category), "days": days, "covers_from": covers_from,
        "trip_id": trip_id, "home_trip": home_trip,
    })
    allocation.rebuild(conn, [eid])
    conn.commit()
    return eid


def _trip(conn, name, hometown=0):
    tid = conn.insert("trips", {"name": name, "hometown": hometown})
    conn.commit()
    return tid


def _period(a_start="2026-09", a_end="2026-09", b_start="2026-10", b_end="2026-10"):
    return {"a_start": a_start, "a_end": a_end, "b_start": b_start, "b_end": b_end}


# --------------------------------------------------------------------- API validation
def test_compare_requires_valid_bounds(logged_in):
    assert logged_in.get("/api/stats/compare", params=_period()).status_code == 200
    for missing in ("a_start", "a_end", "b_start", "b_end"):
        params = _period()
        del params[missing]
        r = logged_in.get("/api/stats/compare", params=params)
        assert r.status_code == 422
        assert missing in r.json()["detail"] and "required" in r.json()["detail"]
    for bad in ("2026-13", "2026-09-31", "09/2026", "2026-9-1", "2026-W01-1", "20260901"):
        r = logged_in.get("/api/stats/compare", params=_period(a_start=bad))
        assert r.status_code == 422, bad
        assert "a_start" in r.json()["detail"]
    r = logged_in.get("/api/stats/compare", params=_period(a_start="2026-10", a_end="2026-09"))
    assert r.status_code == 422
    assert "a_start" in r.json()["detail"] and "a_end" in r.json()["detail"]
    r = logged_in.get("/api/stats/compare", params=_period(b_start="2026-12-31", b_end="2026-12-01"))
    assert r.status_code == 422
    assert "b_start" in r.json()["detail"] and "b_end" in r.json()["detail"]
    assert logged_in.get("/api/stats/compare", params={**_period(), "basis": "nope"}).status_code == 422
    assert logged_in.get("/api/stats/compare", params={**_period(), "ccy": "USD"}).status_code == 422


def test_compare_endpoint_shape_and_etag(logged_in):
    logged_in.post("/api/import", files={"file": ("e.csv", FIXTURE.read_bytes(), "text/csv")},
                   data={"mode": "replace", "dry_run": "false"})
    r = logged_in.get("/api/stats/compare", params=_period())
    assert r.status_code == 200
    body = r.json()
    assert body["periods"]["a"] == {"start": "2026-09-01", "end": "2026-09-30", "days": 30}
    assert body["periods"]["b"] == {"start": "2026-10-01", "end": "2026-10-31", "days": 31}
    assert set(body["kpis"]["a"]) >= {"total", "per_day", "payments", "avg_ticket"}
    assert body["categories"] and {"a", "b", "delta", "category_id"} <= set(body["categories"][0])
    assert body["waterfall"]["reconciled"] is True
    assert body["drilldown"]["endpoint"] == "/api/expenses"
    assert body["caveats"]
    tag = r.headers["etag"]
    assert logged_in.get("/api/stats/compare", params=_period(),
                         headers={"If-None-Match": tag}).status_code == 304


# --------------------------------------------------------------------- canonical parity
@pytest.mark.parametrize("basis", ["paid", "spread"])
@pytest.mark.parametrize("ccy", ["CHF", "EUR"])
@pytest.mark.parametrize("excl_travel,excl_rent", [
    (False, False), (True, False), (False, True), (True, True),
])
def test_compare_matches_overview_totals(conn, basis, ccy, excl_travel, excl_rent):
    _sept(conn)
    periods = [
        ("2026-09", "2026-09", "2026-08", "2026-08"),
        ("2026-09-01", "2026-09-15", "2026-09-16", "2026-09-30"),
        ("2025-09", "2025-09", "2026-09", "2026-09"),
    ]
    for a_start, a_end, b_start, b_end in periods:
        cmp = stats.compare(conn, basis, a_start, a_end, b_start, b_end,
                            excl_travel, excl_rent, ccy)
        ov_a = stats.overview(conn, basis, a_start, a_end, excl_travel, excl_rent, ccy)
        ov_b = stats.overview(conn, basis, b_start, b_end, excl_travel, excl_rent, ccy)
        total_a, total_b = sum(ov_a["total"]), sum(ov_b["total"])
        assert cmp["kpis"]["a"]["total"] == pytest.approx(total_a, abs=0.005)
        assert cmp["kpis"]["b"]["total"] == pytest.approx(total_b, abs=0.005)
        # Category values are cent-rounded; allow only the documented rounding residual.
        assert sum(c["a"] for c in cmp["categories"]) == pytest.approx(total_a, abs=0.02)
        assert sum(c["b"] for c in cmp["categories"]) == pytest.approx(total_b, abs=0.02)
        for key, total in (("a", total_a), ("b", total_b)):
            kpi = cmp["kpis"][key]
            assert kpi["category_rounding"] == pytest.approx(
                kpi["total"] - kpi["category_total"], abs=0.001)
            # Displayed category values + the explicit residual reconcile to the canonical total.
            assert kpi["category_total"] + kpi["category_rounding"] == pytest.approx(total, abs=0.005)


# --------------------------------------------------------------------- waterfall maths
def test_waterfall_reconciles_with_one_sided_and_negative_categories(conn):
    _sept(conn)
    # September has data; add a one-sided October category and a category only in September.
    conn.insert("categories", {"name": "B only", "color": "#123456"})
    conn.commit()
    _expense(conn, "October only", 40, "2026-10-05", "B only")
    _expense(conn, "September only", 25, "2026-09-05", "Charity")
    for basis in ("paid", "spread"):
        cmp = stats.compare(conn, basis, "2026-09-01", "2026-09-30",
                            "2026-10-01", "2026-10-31", ccy="CHF")
        wf = cmp["waterfall"]
        assert wf["a_total"] == cmp["kpis"]["a"]["total"]
        assert wf["b_total"] == cmp["kpis"]["b"]["total"]
        # Exact in integer cents, including the explicit residual.
        lhs = (round(wf["a_total"] * 100)
               + sum(round(s["delta"] * 100) for s in wf["steps"])
               + round(wf["rounding"] * 100))
        assert lhs == round(wf["b_total"] * 100)
        names = {c["name"]: c for c in cmp["categories"]}
        assert names["Charity"]["a"] > 0 and names["Charity"]["b"] == 0
        assert names["B only"]["a"] == 0 and names["B only"]["b"] > 0
        assert any(s["direction"] == "down" and s["delta"] < 0 for s in wf["steps"])
        assert any(s["direction"] == "up" and s["delta"] > 0 for s in wf["steps"])


def test_per_day_normalisation_and_empty_periods(conn):
    _sept(conn)
    cmp = stats.compare(conn, "paid", "2026-09", "2026-09", "2026-10", "2026-10")
    assert cmp["periods"]["a"]["days"] == 30
    assert cmp["periods"]["b"]["days"] == 31
    assert cmp["kpis"]["a"]["per_day"] == pytest.approx(cmp["kpis"]["a"]["total"] / 30, abs=0.005)
    assert cmp["kpis"]["b"]["per_day"] == pytest.approx(cmp["kpis"]["b"]["total"] / 31, abs=0.005)

    empty = stats.compare(conn, "paid", "2025-01-01", "2025-01-31", "2025-02-01", "2025-02-28")
    assert empty["periods"]["a"]["days"] == 31 and empty["periods"]["b"]["days"] == 28
    for key in ("a", "b"):
        assert empty["kpis"][key]["total"] == 0
        assert empty["kpis"][key]["per_day"] == 0
        assert empty["kpis"][key]["payments"] == 0
        assert empty["kpis"][key]["avg_ticket"] == 0
    assert empty["categories"] == []
    assert empty["waterfall"]["steps"] == [] and empty["waterfall"]["rounding"] == 0

    same_day = stats.compare(conn, "paid", "2026-09-01", "2026-09-01", "2026-09-02", "2026-09-02")
    assert same_day["periods"]["a"]["days"] == 1
    assert same_day["kpis"]["a"]["per_day"] == same_day["kpis"]["a"]["total"]


# --------------------------------------------------------------------- payments / avg ticket
def test_payments_and_average_ticket_paid_vs_spread(conn):
    _expense(conn, "Cross-month", 400, "2026-09-30", "Travel", days=4, covers_from="2026-09-30")
    _expense(conn, "Paid in Sep, spread in Oct", 90, "2026-09-25", "Hotel",
             days=3, covers_from="2026-10-01")
    paid_sep = stats.compare(conn, "paid", "2026-09", "2026-09", "2026-10", "2026-10")
    assert paid_sep["kpis"]["a"]["payments"] == 2
    assert paid_sep["kpis"]["a"]["total"] == pytest.approx(490)
    assert paid_sep["kpis"]["a"]["avg_ticket"] == pytest.approx(245)
    assert paid_sep["kpis"]["b"]["payments"] == 0
    assert paid_sep["kpis"]["b"]["avg_ticket"] == 0

    spread = stats.compare(conn, "spread", "2026-09", "2026-09", "2026-10", "2026-10")
    assert spread["kpis"]["a"]["payments"] == 1  # only Cross-month has an allocation in September
    assert spread["kpis"]["a"]["total"] == pytest.approx(100)
    assert spread["kpis"]["a"]["avg_ticket"] == pytest.approx(100)
    assert spread["kpis"]["b"]["payments"] == 2
    assert spread["kpis"]["b"]["total"] == pytest.approx(390)
    assert spread["kpis"]["b"]["avg_ticket"] == pytest.approx(195)


# --------------------------------------------------------------------- trip attribution
def test_trip_attribution_and_exclusions(conn):
    holiday = _trip(conn, "Holiday", hometown=0)
    hometown = _trip(conn, "Hometown", hometown=1)
    _expense(conn, "Holiday dinner", 100, "2026-09-10", "Food", trip_id=holiday, home_trip=0)
    _expense(conn, "Family dinner", 50, "2026-09-11", "Food", trip_id=hometown, home_trip=1)
    _expense(conn, "Flight", 200, "2026-09-12", "Travel")
    _expense(conn, "Rent", 1000, "2026-09-01", "Rent")

    full = stats.compare(conn, "paid", "2026-09", "2026-09", "2026-10", "2026-10")
    cats = {c["name"]: c for c in full["categories"]}
    assert cats["Travel"]["a"] == pytest.approx(300)  # holiday dinner counts as Travel
    assert cats["Food"]["a"] == pytest.approx(50)      # hometown keeps its category
    assert full["kpis"]["a"]["total"] == pytest.approx(1350)

    no_travel = stats.compare(conn, "paid", "2026-09", "2026-09", "2026-10", "2026-10",
                              excl_travel=True)
    assert no_travel["kpis"]["a"]["total"] == pytest.approx(1050)
    no_rent = stats.compare(conn, "paid", "2026-09", "2026-09", "2026-10", "2026-10",
                            excl_rent=True)
    assert no_rent["kpis"]["a"]["total"] == pytest.approx(350)
    everyday = stats.compare(conn, "paid", "2026-09", "2026-09", "2026-10", "2026-10",
                             excl_travel=True, excl_rent=True)
    assert everyday["kpis"]["a"]["total"] == pytest.approx(50)

    # Parity with the canonical overview for the same exclusions.
    ov = stats.overview(conn, "paid", "2026-09", "2026-09", True, True, "CHF")
    assert everyday["kpis"]["a"]["total"] == pytest.approx(sum(ov["total"]), abs=0.005)


# --------------------------------------------------------------------- drill-down population
def _expected_population(conn, basis, start, end, ccy, excl_travel, excl_rent, category_id=None):
    facts = [f for f in stats.load_facts(conn, basis, start, end, ccy)
             if stats.keep(f, excl_travel, excl_rent)]
    if category_id is not None:
        facts = [f for f in facts if f.category_id == category_id]
    return {f.id for f in facts}


def test_expense_drilldown_reproduces_comparison_population(logged_in):
    logged_in.post("/api/import", files={"file": ("e.csv", FIXTURE.read_bytes(), "text/csv")},
                   data={"mode": "replace", "dry_run": "false"})
    conn = db.connect()
    try:
        holiday = _trip(conn, "API Holiday", hometown=0)
        hometown = _trip(conn, "API Hometown", hometown=1)
        _expense(conn, "API holiday dinner", 100, "2026-09-10", "Food",
                 trip_id=holiday, home_trip=0)
        _expense(conn, "API family dinner", 50, "2026-09-11", "Food",
                 trip_id=hometown, home_trip=1)
        _expense(conn, "API rent", 1000, "2026-09-01", "Rent")

        for ccy in ("CHF", "EUR"):
            for basis in ("paid", "spread"):
                for excl_travel, excl_rent in ((False, False), (True, False), (False, True), (True, True)):
                    cmp = logged_in.get("/api/stats/compare", params={
                        "basis": basis, "ccy": ccy, "excl_travel": str(excl_travel).lower(),
                        "excl_rent": str(excl_rent).lower(), **_period(),
                    }).json()
                    sum_field = f"period_sum_{ccy.lower()}"
                    amount_field = f"period_amount_{ccy.lower()}"
                    for row in cmp["categories"]:
                        params = {
                            "basis": basis, "category_id": row["category_id"],
                            "start": cmp["periods"]["a"]["start"], "end": cmp["periods"]["a"]["end"],
                            "excl_travel": str(excl_travel).lower(),
                            "excl_rent": str(excl_rent).lower(), "limit": 5000,
                        }
                        got = logged_in.get("/api/expenses", params=params).json()
                        expected = _expected_population(
                            conn, basis, cmp["periods"]["a"]["start"], cmp["periods"]["a"]["end"],
                            ccy, excl_travel, excl_rent, row["category_id"],
                        )
                        assert {item["id"] for item in got["items"]} == expected
                        assert got["total"] == len(expected)
                        # The drill-down's in-period amount reconciles with the comparison category.
                        assert got[sum_field] == pytest.approx(row["a"], abs=0.02)
                        assert sum(i[amount_field] for i in got["items"]) == pytest.approx(
                            got[sum_field], abs=0.02)
                        # The stats-attributed category is exposed for the UI.
                        assert all(i["stats_category_id"] == row["category_id"] for i in got["items"])
    finally:
        conn.close()


def test_expense_drilldown_spread_allocation_caveat(logged_in):
    logged_in.post("/api/import", files={"file": ("e.csv", FIXTURE.read_bytes(), "text/csv")},
                   data={"mode": "replace", "dry_run": "false"})
    conn = db.connect()
    try:
        eid = _expense(conn, "API cross-month", 400, "2026-09-30", "Travel",
                       days=4, covers_from="2026-09-30")
        cmp = logged_in.get("/api/stats/compare", params={
            "basis": "spread", "ccy": "CHF", **_period(),
        }).json()
        row = next(c for c in cmp["categories"] if c["name"] == "Travel")
        got = logged_in.get("/api/expenses", params={
            "basis": "spread", "category_id": row["category_id"],
            "start": "2026-09-01", "end": "2026-09-30", "limit": 5000,
        }).json()
        item = next(i for i in got["items"] if i["id"] == eid)
        # Full payment amount stays visible, but only the in-period allocation reconciles.
        assert item["amount_chf"] == pytest.approx(400)
        assert item["period_amount_chf"] == pytest.approx(100)
        assert got["period_sum_chf"] == pytest.approx(row["a"], abs=0.02)
        assert got["sum_chf"] != got["period_sum_chf"]
    finally:
        conn.close()


def test_expense_drilldown_validation(logged_in):
    assert logged_in.get("/api/expenses", params={"basis": "nope"}).status_code == 422
    assert logged_in.get("/api/expenses", params={"basis": "spread", "start": "09/2026"}).status_code == 422
    assert logged_in.get("/api/expenses", params={"basis": "spread", "start": "2026-W01-1"}).status_code == 422
    assert logged_in.get("/api/expenses", params={
        "basis": "paid", "start": "2026-10-02", "end": "2026-10-01",
    }).status_code == 422
    # Default list behaviour is unchanged (no stats-only fields).
    plain = logged_in.get("/api/expenses").json()
    assert "period_sum_chf" not in plain and "basis" not in plain