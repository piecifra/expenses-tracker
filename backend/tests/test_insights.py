"""Country, shop page, money flow, forecast, alerts, goals, monthly report, CSV exports."""
import csv
import io
from datetime import date, timedelta

import pytest

from app import insights, stats
from app.importer import export_csv, import_csv

from .conftest import FIXED_TODAY, FIXTURE
from .test_plan import _history_csv


def _sept(conn):
    rep = import_csv(conn, FIXTURE.read_bytes(), mode="replace", dry_run=False)
    assert not rep.errors
    return rep


def test_country_guess_and_roundtrip(conn, tmp_path):
    rep = _sept(conn)
    assert rep.countries_guessed > 0 and any("Country" in w for w in rep.warnings)
    c = dict(conn.execute("SELECT name || '|' || date, country FROM expenses").fetchall())
    assert c["Hypermarket|2026-09-25"] == "FR"          # EUR, no trip -> France
    assert c["Alpine Market|2026-09-22"] == "CH"           # CHF, no trip -> Switzerland
    assert c["Rail Italia|2026-09-01"] == "IT"       # hometown trip -> Italy
    assert c["Riverside Hotel|2026-09-05"] is None  # trip -> unknown
    out = export_csv(conn)
    assert "Country" in out.splitlines()[0]
    assert out.splitlines()[0].endswith("FX Status")
    from app import db
    c2 = db.connect(tmp_path / "x.db")
    db.migrate(c2)
    rep2 = import_csv(c2, out.encode(), mode="replace", dry_run=False)
    assert rep2.countries_guessed == 0  # the column is there now
    assert c2.execute("SELECT country FROM expenses WHERE name = 'Hypermarket' LIMIT 1").fetchone()[0] == "FR"
    c2.close()


def test_migration_v5_backfills_country(tmp_path):
    from app import db
    c = db.connect(tmp_path / "v4.db")
    for i, sql in enumerate(db.MIGRATIONS[:4], start=1):
        c.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {i};\nCOMMIT;")
    db.seed(c)
    cat = c.execute("SELECT id FROM categories WHERE name = 'Groceries'").fetchone()[0]
    for name, cur, home in (("Alpine Market", "CHF", 0), ("Hypermarket", "EUR", 0), ("Local Grocer", "EUR", 1)):
        c.execute("INSERT INTO expenses(name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, category_id, home_trip)"
                  " VALUES (?, 10, ?, '2026-08-01', 1.07, 10, 10, ?, ?)", (name, cur, cat, home))
    c.commit()
    db.migrate(c)
    got = dict(c.execute("SELECT name, country FROM expenses"))
    assert got == {"Alpine Market": "CH", "Hypermarket": "FR", "Local Grocer": "IT"}
    c.close()


def test_country_api(logged_in):
    c = logged_in
    c.post("/api/import", files={"file": ("e.csv", FIXTURE.read_bytes(), "text/csv")}, data={"mode": "replace", "dry_run": "false"})
    assert c.get("/api/suggest", params={"name": "Hypermarket"}).json()["country"] == "FR"
    fr = c.get("/api/expenses", params={"country": "FR", "limit": 500}).json()
    assert fr["total"] > 0 and all(e["country"] == "FR" for e in fr["items"])
    unknown = c.get("/api/expenses", params={"country": "none"}).json()
    ids = [e["id"] for e in unknown["items"]]
    assert ids
    assert c.post("/api/expenses/bulk-update", json={"ids": ids[:2], "country": "gb"}).json()["updated"] == 2
    assert c.get("/api/expenses", params={"country": "GB"}).json()["total"] == 2
    meta = c.get("/api/meta").json()
    assert "CH" in meta["countries"] and "GB" in meta["countries"]
    cats = {x["name"]: x["id"] for x in meta["categories"]}
    e = c.post("/api/expenses", json={"name": "Corner Shop", "amount": 12, "currency": "CHF", "date": "2026-10-20",
                                      "category_id": cats["Groceries"], "country": "ch"}).json()
    assert e["country"] == "CH"


def test_overview_new_series(conn):
    _sept(conn)
    ov = stats.overview(conn, "spread", "2026-09", "2026-09")
    assert sum(v for _, v in ov["daily"]) == pytest.approx(ov["total"][0], abs=0.05)
    assert sum(s[0] for s in ov["by_country"].values()) == pytest.approx(ov["total"][0], abs=0.05)
    assert "FR" in ov["groceries_by_country"] and "CH" in ov["groceries_by_country"]
    assert {b["country"] for b in ov["groceries_baskets"]} >= {"CH", "FR"}
    flow = ov["flow"]
    assert sum(flow["fixed"].values()) + sum(flow["variable"].values()) == pytest.approx(ov["total"][0], abs=0.05)


def test_shop_summary(conn):
    _sept(conn)
    s = insights.shop_summary(conn, "alpine market")
    assert s["found"] and s["name"] == "Alpine Market" and s["category"] == "Groceries"
    assert s["count"] == 5 and s["total"] == pytest.approx(9.45 + 21.65 + 4.00 + 85.85 + 3.35, abs=0.01)
    assert len(s["months"]) == len(s["spend"]) == len(s["visits"])
    assert s["share_of_category"] > 0 and s["rank"] >= 1
    assert not insights.shop_summary(conn, "Nowhere")["found"]


def test_forecast(conn):
    import_csv(conn, _history_csv(), mode="replace", dry_run=False)
    # A trip paid today and spread over 3 days next month: it shows as "booked".
    cat = conn.execute("SELECT id FROM categories WHERE name = 'Travel'").fetchone()[0]
    conn.execute("INSERT INTO expenses(name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, category_id, days, covers_from)"
                 " VALUES ('Flight', 300, 'CHF', ?, 1.07, 300, 321, ?, 3, '2026-11-10')", (FIXED_TODAY.isoformat(), cat))
    from app import allocation
    allocation.rebuild(conn)
    f = insights.forecast(conn)
    months = {m["month"]: m for m in f["months"]}
    assert list(months) == ["2026-10", "2026-11", "2026-12", "2027-01"]
    nov = months["2026-11"]
    assert any(i["name"] == "Rent" for i in nov["fixed_items"])
    assert nov["booked"] == pytest.approx(300)
    assert f["variable_avg"] > 0
    assert nov["total"] == pytest.approx(nov["fixed"] + nov["variable"] + nov["booked"], abs=0.05)
    jan = months["2027-01"]
    assert any(i["name"] == "Insurer" for i in jan["fixed_items"])  # yearly, due in January
    assert months["2026-10"]["spent_so_far"] is not None


def test_alerts(conn):
    import_csv(conn, _history_csv(), mode="replace", dry_run=False)
    cat = {r[0]: r[1] for r in conn.execute("SELECT name, id FROM categories")}
    # Mobile Plus goes up in price on the 8th of this month; a very expensive grocery run 3 days ago.
    conn.execute("UPDATE expenses SET amount = 54.90, amount_chf = 54.90 WHERE name = 'Mobile Plus' AND date = '2026-10-08'")
    conn.execute("INSERT INTO expenses(name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, category_id)"
                 " VALUES ('Big Basket', 640, 'CHF', ?, 1.07, 640, 685, ?)",
                 ((FIXED_TODAY - timedelta(days=3)).isoformat(), cat["Groceries"]))
    # Broadcast Fee was due on 15 September: delete it to simulate a forgotten payment.
    conn.execute("DELETE FROM expenses WHERE name = 'Broadcast Fee' AND date = '2026-09-15'")
    from app import allocation
    allocation.rebuild(conn)
    al = insights.alerts(conn)
    kinds = {a["kind"]: a for a in al}
    assert "price" in kinds and "Mobile Plus" in kinds["price"]["title"]
    assert "big" in kinds and "Big Basket" in kinds["big"]["title"]
    key = kinds["price"]["key"]
    insights.dismiss(conn, key)
    assert key not in {a["key"] for a in insights.alerts(conn)}


def test_alert_late_payment(conn):
    import_csv(conn, _history_csv(), mode="replace", dry_run=False)
    conn.execute("DELETE FROM expenses WHERE name = 'Mobile Plus' AND date = '2026-10-08'")  # September was the last one
    from app import allocation
    allocation.rebuild(conn)
    late = [a for a in insights.alerts(conn) if a["kind"] == "late"]
    assert any("Mobile Plus" in a["title"] for a in late)


def test_goals_api(logged_in):
    c = logged_in
    gid = c.post("/api/goals", json={"name": "New Kitchen 2027", "target": 4000, "currency": "CHF", "target_date": "2027-06-30"}).json()["id"]
    for d, a in (("2026-08-25", 500), ("2026-09-25", 500), ("2026-10-15", 500)):
        assert c.post(f"/api/goals/{gid}/contributions", json={"date": d, "amount": a}).status_code == 201
    g = c.get("/api/goals").json()[0]
    assert g["saved"] == 1500 and g["pct"] == pytest.approx(37.5) and g["left"] == 2500
    assert g["pace"] == pytest.approx(500) and g["eta"] and g["need_per_month"] > 0
    cid = g["contributions"][0]["id"]
    assert c.delete(f"/api/goals/{gid}/contributions/{cid}").status_code == 204
    assert c.put(f"/api/goals/{gid}", json={"name": "New Kitchen", "target": 3000, "currency": "CHF"}).status_code == 200
    assert c.get("/api/goals").json()[0]["target"] == 3000
    assert c.delete(f"/api/goals/{gid}").status_code == 204


def test_report_and_exports(logged_in):
    c = logged_in
    c.post("/api/import", files={"file": ("e.csv", FIXTURE.read_bytes(), "text/csv")}, data={"mode": "replace", "dry_run": "false"})
    r = c.get("/api/report", params={"month": "2026-09"})
    assert r.status_code == 200 and "September 2026" in r.text and "4'808.51" in r.text
    assert c.get("/api/report/status").json()["email_configured"] is False
    assert c.post("/api/report/send", params={"month": "2026-09"}).status_code == 400
    w = c.post("/api/exports/run").json()["written"]
    assert {p.rsplit("/", 1)[1] for p in w} == {"expenses.csv", "income.csv", "fuel.csv"}
    lst = c.get("/api/exports").json()
    assert {f["name"] for f in lst["latest"]} == {"expenses.csv", "income.csv", "fuel.csv"} and lst["dated"]
    with open(w[0], encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert rows[0][0] == "Name" and len(rows) == 50


def test_shop_forecast_alerts_endpoints(logged_in):
    c = logged_in
    c.post("/api/import", files={"file": ("h.csv", _history_csv(), "text/csv")}, data={"mode": "replace", "dry_run": "false"})
    assert c.get("/api/stats/shop", params={"name": "Rent"}).json()["count"] > 20
    assert len(c.get("/api/stats/forecast", params={"ccy": "EUR"}).json()["months"]) == 4
    al = c.get("/api/alerts").json()
    assert isinstance(al, list)
    assert c.post("/api/alerts/reset").status_code == 200


def test_monthly_report_task_and_email(conn, monkeypatch, tmp_path):
    """The 1st-of-month job saves the report and e-mails it when SMTP is set up."""
    _sept(conn)
    conn.commit()
    from app import config, db, report, tasks
    monkeypatch.setattr(db, "connect", lambda path=None, _c=conn: _Proxy(_c))
    monkeypatch.setattr(tasks, "connect", lambda path=None, _c=conn: _Proxy(_c))
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None): sent.append(("connect", host, port))
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, context=None): sent.append(("tls",))
        def login(self, u, p): sent.append(("login", u))
        def send_message(self, msg): sent.append(("send", msg["To"], msg["Subject"]))

    s = config.get_settings()
    monkeypatch.setattr(config, "get_settings", lambda: s.__class__(**{**s.__dict__, "smtp_host": "smtp.test", "smtp_user": "me@test",
                                                                       "smtp_password": "x", "smtp_from": "me@test", "report_email": "me@test",
                                                                       "reports_dir": tmp_path / "reports"}))
    monkeypatch.setattr(report, "get_settings", config.get_settings)
    monkeypatch.setattr(report.smtplib, "SMTP", FakeSMTP)
    path = tasks.monthly_report("2026-09")
    assert path.endswith("report-2026-09.html") and "September 2026" in open(path, encoding="utf-8").read()
    assert ("send", "me@test", "Expenses · September 2026") in sent and ("tls",) in sent


class _Proxy:
    """A connection wrapper whose close() does nothing (the test fixture closes the real one)."""
    def __init__(self, c): self._c = c
    def close(self): pass
    def __getattr__(self, k): return getattr(self._c, k)


def test_trip_country(logged_in):
    """A holiday in Italy (not the hometown): the trip's country becomes the default for its expenses."""
    c = logged_in
    c.post("/api/import", files={"file": ("e.csv", FIXTURE.read_bytes(), "text/csv")}, data={"mode": "replace", "dry_run": "false"})
    trips = {t["name"]: t for t in c.get("/api/meta").json()["trips"]}
    west_trip = trips["Trip West 09/2026"]
    assert west_trip["last_country"] is None  # trip expenses had no country
    r = c.put(f"/api/trips/{west_trip['id']}", json={"name": "Trip West 09/2026", "country": "United Kingdom"})
    assert r.status_code == 200
    got = c.get("/api/expenses", params={"trip_id": west_trip["id"]}).json()["items"]
    assert got and all(e["country"] == "GB" for e in got)
    trips = {t["name"]: t for t in c.get("/api/meta").json()["trips"]}
    assert trips["Trip West 09/2026"]["last_country"] == "GB"
    # A new trip with a country: expenses added later keep the country sent by the form.
    t = c.post("/api/trips", json={"name": "Coast 07/2027", "country": "Italia"}).json()
    cats = {x["name"]: x["id"] for x in c.get("/api/meta").json()["categories"]}
    e = c.post("/api/expenses", json={"name": "Trattoria", "amount": 40, "currency": "EUR", "date": "2026-10-20",
                                      "category_id": cats["Food"], "trip_id": t["id"], "country": "IT"}).json()
    assert e["country"] == "IT" and e["home_trip"] == 0


def test_hometown_belongs_to_trip(logged_in):
    """Flow: country on each expense; a trip is picked or created; 'hometown' ticked for visits home only."""
    c = logged_in
    cats = {x["name"]: x["id"] for x in c.get("/api/meta").json()["categories"]}
    base = {"currency": "EUR", "date": "2026-10-20", "category_id": cats["Food"]}
    # Holiday at the coast: a trip, Italy, not hometown.
    e1 = c.post("/api/expenses", json={**base, "name": "Trattoria", "amount": 40, "new_trip": "Coast 07/2027", "country": "IT"}).json()
    assert e1["trip"] == "Coast 07/2027" and e1["country"] == "IT" and e1["home_trip"] == 0
    # Spain: a trip with an "other" country.
    e2 = c.post("/api/expenses", json={**base, "name": "Tapas", "amount": 30, "new_trip": "Capital 05/2027", "country": "ES"}).json()
    assert e2["country"] == "ES" and e2["home_trip"] == 0
    # Back home: trip + hometown ticked once -> the whole trip is a hometown visit.
    e3 = c.post("/api/expenses", json={**base, "name": "Arancini", "amount": 8, "new_trip": "Hometown 12/2026", "country": "IT", "home_trip": True}).json()
    trips = {t["name"]: t for t in c.get("/api/meta").json()["trips"]}
    cat_trip = trips["Hometown 12/2026"]
    assert cat_trip["hometown"] == 1 and trips["Coast 07/2027"]["hometown"] == 0 and cat_trip["country"] == "IT"
    e4 = c.post("/api/expenses", json={**base, "name": "Granita", "amount": 4, "trip_id": cat_trip["id"], "country": "IT", "home_trip": True}).json()
    assert e4["home_trip"] == 1
    # Unticking hometown in the trip settings updates all its expenses.
    c.put(f"/api/trips/{cat_trip['id']}", json={"name": "Hometown 12/2026", "country": "IT", "hometown": False})
    got = c.get("/api/expenses", params={"trip_id": cat_trip["id"]}).json()["items"]
    assert {e["home_trip"] for e in got} == {0}
    # Bulk: marking one expense of the trip as hometown marks the trip again.
    c.post("/api/expenses/bulk-update", json={"ids": [e3["id"]], "home_trip": True})
    got = c.get("/api/expenses", params={"trip_id": cat_trip["id"]}).json()["items"]
    assert {e["home_trip"] for e in got} == {1}
    ts = {t["name"]: t for t in c.get("/api/stats/trips").json()["trips"]}
    assert ts["Hometown 12/2026"]["hometown"] and not ts["Coast 07/2027"]["hometown"] and not ts["Capital 05/2027"]["hometown"]


def test_migration_v6_hometown_trips(tmp_path):
    from app import db
    c = db.connect(tmp_path / "v5.db")
    for i, sql in enumerate(db.MIGRATIONS[:5], start=1):
        c.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {i};\nCOMMIT;")
    db.seed(c)
    cat = c.execute("SELECT id FROM categories LIMIT 1").fetchone()[0]
    c.execute("INSERT INTO trips(id, name) VALUES (1, 'Hometown 08/2026'), (2, 'Trip West 09/2026')")
    for name, trip, home in (("Pizza", 1, 1), ("Train", 1, 0), ("Hotel", 2, 0)):
        c.execute("INSERT INTO expenses(name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, category_id, trip_id, home_trip)"
                  " VALUES (?, 10, 'EUR', '2026-08-28', 1.07, 9.3, 10, ?, ?, ?)", (name, cat, trip, home))
    c.commit()
    db.migrate(c)
    assert dict(c.execute("SELECT name, hometown FROM trips")) == {"Hometown 08/2026": 1, "Trip West 09/2026": 0}
    assert dict(c.execute("SELECT name, home_trip FROM expenses")) == {"Pizza": 1, "Train": 1, "Hotel": 0}
    c.close()
