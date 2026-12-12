"""Budgets, fixed costs, statement check and income."""
from datetime import date, timedelta

import pytest

from app import fixed, stats
from app.importer import import_csv

from .conftest import FIXED_TODAY, FIXTURE


def _history_csv() -> bytes:
    """Two years of rent, phone, a quarterly fee, a yearly insurance and frequent groceries."""
    lines = ["Name,Amount,Category,Currency,Date,CHFEUR,Payment Method"]
    d = date(2024, 10, 1)
    i = 0
    while d <= FIXED_TODAY:
        if d.day == 27:
            lines.append(f"Rent,1920.00,Rent,CHF,{d:%Y/%m/%d},1.07,Bank B")
        if d.day == 8:
            lines.append(f"Mobile Plus,49.90,Bills & Utilities,CHF,{d:%Y/%m/%d},1.07,Card A")
        if d.day == 15 and d.month in (3, 6, 9, 12):
            lines.append(f"Broadcast Fee,83.50,Bills & Utilities,CHF,{d:%Y/%m/%d},1.07,Bank A")
        if d.month == 1 and d.day == 10:
            lines.append(f"Insurer,480.00,Bills & Utilities,CHF,{d:%Y/%m/%d},1.07,Bank A")
        if i % 3 == 0:
            lines.append(f"Alpine Market,{10 + (i * 7) % 60}.00,Groceries,CHF,{d:%Y/%m/%d},1.07,Card A")
        if (d.year, d.month, d.day) in ((2025, 3, 4), (2026, 3, 3)):  # two shopping trips a year apart: not a yearly bill
            lines.append(f"Budget Grocer,{40 if d.year == 2025 else 52}.00,Groceries,CHF,{d:%Y/%m/%d},1.07,Card A")
        if d.year == 2025 and d.month <= 6 and d.day == 2:  # gym membership that stopped: not active any more
            lines.append(f"Gym,60.00,Entertainment,CHF,{d:%Y/%m/%d},1.07,Card C")
        d += timedelta(days=1)
        i += 1
    return "\n".join(lines).encode()


def test_fixed_detection(conn):
    rep = import_csv(conn, _history_csv(), mode="replace", dry_run=False)
    assert not rep.errors
    res = fixed.detect(conn, FIXED_TODAY)
    by = {x["name"]: x for x in res["items"]}
    assert by["Rent"]["frequency"] == "monthly" and by["Rent"]["monthly"] == pytest.approx(1920, rel=0.06)
    assert by["Mobile Plus"]["frequency"] == "monthly"
    assert by["Broadcast Fee"]["frequency"] == "quarterly" and by["Broadcast Fee"]["monthly"] == pytest.approx(83.5 / 3, rel=0.1)
    assert by["Insurer"]["frequency"] == "yearly"
    assert "Alpine Market" not in by and "Gym" not in by and "Budget Grocer" not in by
    # Corrections win over detection.
    conn.execute("INSERT INTO shop_rules(name, fixed) VALUES ('mobile plus', 0), ('Alpine Market', 1)")
    res = fixed.detect(conn, FIXED_TODAY)
    names = {x["name"] for x in res["items"]}
    assert "Mobile Plus" not in names and "Alpine Market" in names
    assert "Mobile Plus" in {x["name"] for x in res["excluded"]}
    ov = stats.overview(conn, "paid", "2026-09", "2026-09")
    assert ov["fixed"][0] + ov["variable"][0] == pytest.approx(ov["total"][0], abs=0.02)


def test_budgets_api(logged_in):
    c = logged_in
    c.post("/api/import", files={"file": ("e.csv", FIXTURE.read_bytes(), "text/csv")}, data={"mode": "replace", "dry_run": "false"})
    cats = {x["name"]: x["id"] for x in c.get("/api/meta").json()["categories"]}
    r = c.put("/api/budgets", json={"total": {"amount": 4000, "currency": "CHF"},
                                    "categories": [{"category_id": cats["Groceries"], "amount": 150, "currency": "CHF"},
                                                   {"category_id": cats["Food"], "amount": 1000, "currency": "CHF"}]})
    assert r.status_code == 200, r.text
    m = c.get("/api/stats/month", params={"month": "2026-09", "basis": "paid"}).json()
    b = {x["name"]: x for x in m["budgets"]}
    assert b["Groceries"]["status"] == "over" and b["Groceries"]["spent"] > 150
    assert b["Food"]["status"] == "ok"
    assert m["budget_total"]["status"] == "over"  # 4,544.94 paid > 4,000
    eur = c.get("/api/stats/month", params={"month": "2026-09", "basis": "paid", "ccy": "EUR"}).json()
    assert eur["budget_total"]["budget"] != 4000  # converted to EUR
    ed = c.get("/api/budgets").json()
    assert ed["total"]["amount"] == 4000 and any(x["avg6"] > 0 for x in ed["categories"])
    ov = c.get("/api/stats/overview", params={"basis": "paid"}).json()
    assert ov["budget_total"] == 4000


def test_statement_period():
    assert stats.statement_period("2026-09", 1) == (date(2026, 9, 1), date(2026, 9, 30))
    assert stats.statement_period("2026-09", 20) == (date(2026, 8, 20), date(2026, 9, 19))
    assert stats.statement_period("2026-01", 15) == (date(2025, 12, 15), date(2026, 1, 14))


def test_statements_api(logged_in):
    c = logged_in
    c.post("/api/import", files={"file": ("e.csv", FIXTURE.read_bytes(), "text/csv")}, data={"mode": "replace", "dry_run": "false"})
    amex = next(p for p in c.get("/api/meta").json()["payment_methods"] if p["name"] == "Card A")

    def sept():
        rec = c.get("/api/statements").json()
        assert "Cash" not in {k["name"] for k in rec["cards"]}
        return next(p for p in next(k for k in rec["cards"] if k["id"] == amex["id"])["periods"] if p["period"] == "2026-09")

    recorded = sept()["recorded"]
    assert recorded > 0 and sept()["statement"] is None
    body = {"payment_method_id": amex["id"], "period": "2026-09", "amount": recorded + 0.5}
    assert c.put("/api/statements", json=body).status_code == 200
    assert sept()["ok"] is True and sept()["diff"] == pytest.approx(0.5)
    c.put("/api/statements", json={**body, "amount": recorded + 80})
    assert sept()["ok"] is False
    # Changing the billing day moves the period.
    r = c.put(f"/api/payment_methods/{amex['id']}", json={"name": "Card A", "is_card": True, "currency": "CHF", "cycle_day": 20})
    assert r.status_code == 200 and r.json()["cycle_day"] == 20
    assert (sept()["from"], sept()["to"]) == ("2026-08-20", "2026-09-19")


def test_income_and_savings(logged_in):
    c = logged_in
    c.post("/api/import", files={"file": ("e.csv", FIXTURE.read_bytes(), "text/csv")}, data={"mode": "replace", "dry_run": "false"})
    r = c.post("/api/income", json={"name": "Salary", "amount": 9000, "currency": "CHF", "date": "2026-09-25"})
    assert r.status_code == 201
    inc = r.json()
    m = c.get("/api/stats/month", params={"month": "2026-09", "basis": "spread"}).json()
    assert m["income"] == 9000
    assert m["savings"] == pytest.approx(9000 - 4808.51, abs=0.05)
    assert m["savings_rate"] == pytest.approx(100 * (9000 - 4808.51) / 9000, abs=0.05)
    ov = c.get("/api/stats/overview", params={"basis": "spread", "start": "2026-09", "end": "2026-09"}).json()
    assert ov["has_income"] and ov["income"] == [9000]
    r = c.put(f"/api/income/{inc['id']}", json={"name": "Salary", "amount": 9100, "currency": "CHF", "date": "2026-09-25"})
    assert r.json()["amount_chf"] == 9100
    lst = c.get("/api/income").json()
    assert lst["names"] == ["Salary"] and len(lst["items"]) == 1
    assert c.delete(f"/api/income/{inc['id']}").status_code == 204


def test_fixed_api_and_rules(logged_in):
    c = logged_in
    c.post("/api/import", files={"file": ("h.csv", _history_csv(), "text/csv")}, data={"mode": "replace", "dry_run": "false"})
    f = c.get("/api/fixed").json()
    assert f["monthly_total"] > 1920
    assert c.put("/api/shop_rules", json={"name": "Rent", "fixed": False}).status_code == 200
    assert "Rent" not in {x["name"] for x in c.get("/api/fixed").json()["items"]}
    c.put("/api/shop_rules", json={"name": "Rent", "fixed": None})
    assert "Rent" in {x["name"] for x in c.get("/api/fixed").json()["items"]}
    m = c.get("/api/stats/month", params={"month": "2026-10"}).json()
    assert any(u["name"] == "Rent" for u in m["upcoming"])  # due on the 27th


def test_current_month_compare_and_projection(conn):
    """Mid-month: compare with the same days of last month; rent not paid yet counts in the projection."""
    import_csv(conn, _history_csv(), mode="replace", dry_run=False)
    m = stats.month_summary(conn, "2026-10", "paid")
    assert m["is_current"] and m["compare_day"] == 21
    sep_to_21 = conn.execute(
        "SELECT SUM(amount_chf) FROM expenses WHERE date BETWEEN '2026-09-01' AND '2026-09-21'").fetchone()[0]
    assert m["prev_to_date"] == pytest.approx(sep_to_21, abs=0.01)
    assert m["delta_pct"] == pytest.approx(100 * (m["total"] - sep_to_21) / sep_to_21, abs=0.05)
    assert "Rent" in m["fixed_still_due_names"] and m["fixed_still_due"] >= 1920
    assert m["projection"] > m["total"] + 1900
    past = stats.month_summary(conn, "2026-09", "paid")
    assert past["prev_to_date"] is None and past["fixed_still_due"] is None


def test_ytd_starts_with_data(conn):
    import_csv(conn, FIXTURE.read_bytes(), mode="replace", dry_run=False)
    ov = stats.overview(conn, "paid", None, None)
    first = ov["months"][0]
    y = first[:4]
    before = [v for k, v in enumerate(ov["yoy_cumulative"][y]) if f"{y}-{k + 1:02d}" < first]
    assert all(v is None for v in before)
