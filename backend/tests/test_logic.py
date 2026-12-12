"""Import + calculations, checked against numbers read from the Google Sheet for September 2026."""
import csv

import pytest

from app import allocation, stats
from app.importer import import_csv, parse_date, parse_number

from .conftest import FIXTURE


@pytest.mark.parametrize("text,expected", [
    ("1,920.00", 1920.0), ("1.920,00", 1920.0), ("22,16", 22.16), ("22.16", 22.16), ("1'920.50", 1920.5),
    ("CHF 12.30", 12.3), ("-5", -5.0), ("1,920", 1920.0), ("", None),
])
def test_parse_number(text, expected):
    assert parse_number(text) == expected


def test_parse_date():
    assert parse_date("2026/09/11") == ("2026-09-11", False)
    assert parse_date("2026-09-11") == ("2026-09-11", False)
    assert parse_date("01/07/2026") == ("2026-07-01", True)  # day-first
    assert parse_date("") == (None, False)
    with pytest.raises(ValueError):
        parse_date("yesterday")


def _imported(conn):
    rep = import_csv(conn, FIXTURE.read_bytes(), mode="replace", dry_run=False)
    assert not rep.errors, rep.errors
    return rep


def test_import_report(conn):
    dry = import_csv(conn, FIXTURE.read_bytes(), mode="replace", dry_run=True)
    assert dry.imported == 49
    assert conn.execute("SELECT COUNT(*) FROM expenses").fetchone()[0] == 0  # dry run wrote nothing
    rep = _imported(conn)
    assert rep.imported == 49
    assert "Card G" in rep.new_payment_methods
    assert any("DD/MM/YYYY" in w for w in rep.warnings)
    again = import_csv(conn, FIXTURE.read_bytes(), mode="append", dry_run=False)
    assert again.imported == 0 and again.skipped_duplicates == 49


def test_september_matches_sheet(conn):
    _imported(conn)
    ov = stats.overview(conn, "spread", "2026-09", "2026-09")
    v = ov["variants"]
    # Values from 'Chart Data' > "Monthly totals: full vs excl. Travel vs excl. Rent (CHF, amortized)", row 2026/09
    assert v["full"][0] == pytest.approx(4808.51, abs=0.03)
    # In the sheet's data every trip expense is in the Travel category, so "without travel" matches it exactly.
    assert v["excl_travel"][0] == pytest.approx(2917.93, abs=0.03)
    assert v["excl_rent"][0] == pytest.approx(2888.51, abs=0.03)
    assert v["everyday"][0] == pytest.approx(997.93, abs=0.03)
    paid = stats.overview(conn, "paid", "2026-09", "2026-09")
    assert paid["total"][0] == pytest.approx(4544.94, abs=0.03)  # sum of 'CHF Price' for September rows


def test_spread_rule(conn):
    _imported(conn)
    days = [r[0] for r in conn.execute(
        "SELECT a.day FROM daily_allocation a JOIN expenses e ON e.id = a.expense_id WHERE e.name = 'Trip Deposit' ORDER BY a.day")]
    assert days == ["2026-07-01", "2026-07-02", "2026-07-03"]  # the sheet put it in January (read as 01/07 US-style)
    s = conn.execute("SELECT SUM(amount_chf) FROM daily_allocation").fetchone()[0]
    assert s == pytest.approx(conn.execute("SELECT SUM(amount_chf) FROM expenses").fetchone()[0])


def test_cards_table(conn):
    """One column per payment method used in the period: cards, bank accounts and cash (1 to 1, no mapping)."""
    _imported(conn)
    expected: dict[str, float] = {}
    total = 0.0
    with FIXTURE.open() as fh:
        for row in csv.DictReader(fh):
            if row["Date"].startswith("2026/09"):
                v = float(row["CHF Price"].replace(",", ""))
                total += v
                if row["Payment Method"]:
                    expected[row["Payment Method"]] = expected.get(row["Payment Method"], 0) + v
    t = stats.cards_table(conn, "2026-09", "2026-09")
    got = t["rows"][0]["methods"]
    assert set(got) == set(expected)
    for pm, val in expected.items():
        assert got[pm] == pytest.approx(val, abs=0.02), pm
    assert got["Cash"] == pytest.approx(40, abs=0.01) and got["Bank B"] == pytest.approx(1920, abs=0.01)
    assert t["rows"][0]["total"] == pytest.approx(total, abs=0.05)
    assert t["ids"]["Card A"] > 0


def test_month_summary_and_trips(conn):
    _imported(conn)
    m = stats.month_summary(conn, "2026-09", "spread")
    assert m["total"] == pytest.approx(4808.51, abs=0.03)
    assert m["essential"] + m["non_essential"] == pytest.approx(m["total"], abs=0.01)
    assert m["cumulative"][-1] == pytest.approx(m["total"], abs=0.01)
    ts = stats.trips_summary(conn)
    trips = {t["name"]: t for t in ts["trips"]}
    assert trips["Hometown 08/2026"]["hometown"] and not trips["Trip West 09/2026"]["hometown"]
    man = trips["Trip North 09/2026"]
    assert (man["from"], man["to"], man["days"]) == ("2026-09-11", "2026-09-13", 3)
    assert man["value"] == pytest.approx(263.56 + 11.20 + 202 + 260.87 + 4.00, abs=0.01)


def test_overview_shapes(conn):
    _imported(conn)
    ov = stats.overview(conn, "spread", None, None, excl_rent=True)
    n = len(ov["months"])
    assert ov["months"][0] == "2026-03" and ov["months"][-1] == "2026-10"
    for key in ("total", "essential", "weekend", "hometown", "paid_in_eur", "tx_count", "rolling3"):
        assert len(ov[key]) == n, key
    assert all(s["name"] != "Rent" for s in ov["top_shops"])
    assert ov["pareto"][0]["value"] >= ov["pareto"][-1]["value"]
    assert "Rent" not in ov["by_category"]
    s = ov["summary"]
    assert s["essential"] + s["non_essential"] == pytest.approx(s["total"], abs=0.05)
    # The summary ignores the excl. switches: it matches the sheet's key figures.
    assert s["total"] == pytest.approx(sum(ov["variants"]["full"]), abs=0.05)
    assert s["without_travel"] == pytest.approx(sum(ov["variants"]["excl_travel"]), abs=0.05)
    assert s["total"] > sum(ov["total"])  # rent is excluded from the charts only


def test_eur_display(conn):
    _imported(conn)
    expected = 0.0
    with FIXTURE.open() as fh:
        for row in csv.DictReader(fh):
            if row["Date"].startswith("2026/09"):
                expected += float(row["EUR Price"].replace(",", ""))
    paid = stats.overview(conn, "paid", "2026-09", "2026-09", ccy="EUR")
    assert paid["ccy"] == "EUR"
    assert paid["total"][0] == pytest.approx(expected, abs=0.1)  # sheet column 'EUR Price', rounded per row
    m = stats.month_summary(conn, "2026-09", "paid", "EUR")
    assert m["total"] == pytest.approx(expected, abs=0.1)
    assert m["total_alt"] == pytest.approx(4544.94, abs=0.03)  # the other currency is CHF


def test_migration_from_v1(tmp_path):
    from app import db
    c = db.connect(tmp_path / "old.db")
    c.executescript("BEGIN;\n" + db.MIGRATIONS[0] + "\nPRAGMA user_version = 1;\nCOMMIT;")
    c.execute("INSERT INTO cards(name) VALUES ('Old card')")
    c.commit()
    db.migrate(c)
    assert c.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    for table in ("budgets", "shop_rules", "statements", "income"):
        c.execute(f"SELECT * FROM {table}")
    c.close()


def test_migration_v2_to_v3_keeps_statements(tmp_path):
    """Card settings and statements move onto the payment methods."""
    from app import db
    c = db.connect(tmp_path / "v2.db")
    for i, sql in enumerate(db.MIGRATIONS[:2], start=1):
        c.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {i};\nCOMMIT;")
    c.execute("INSERT INTO cards(id, name, currency, cycle_day) VALUES (1, 'Card A', 'CHF', 20), (2, 'Card E', 'EUR', 1)")
    c.execute("INSERT INTO payment_methods(name, card_id) VALUES ('Card A', 1), ('Card B', 1), "
              "('Card E', 2), ('Cash', NULL)")
    c.execute("INSERT INTO payment_methods(name, card_id, reviewed) VALUES ('Card G', NULL, 0)")
    c.execute("INSERT INTO statements(card_id, period, amount) VALUES (1, '2026-09', 500), (2, '2026-09', 80)")
    c.commit()
    db.migrate(c)
    pm = {r["name"]: dict(r) for r in c.execute("SELECT * FROM payment_methods")}
    assert (pm["Card A"]["is_card"], pm["Card A"]["cycle_day"]) == (1, 20)
    assert pm["Card E"]["currency"] == "EUR"
    assert pm["Cash"]["is_card"] == 0 and pm["Card G"]["is_card"] == 1
    st = {r[0]: r[1] for r in c.execute(
        "SELECT p.name, s.amount FROM statements s JOIN payment_methods p ON p.id = s.payment_method_id")}
    assert st == {"Card A": 500, "Card E": 80}
    c.close()


def test_hometown_trip(conn, tmp_path):
    """The sheet's 'In Italy' column becomes 'Hometown trip' (also for databases created before the rename)."""
    rep = _imported(conn)
    n = conn.execute("SELECT COUNT(*) FROM expenses WHERE home_trip = 1").fetchone()[0]
    assert n == 3  # Rail Italia, National Rail and (in this old snapshot of the sheet) Trip Deposit
    from app import db
    from app.importer import export_csv
    out = export_csv(conn)
    assert "Hometown trip" in out.splitlines()[0].split(",")
    c2 = db.connect(tmp_path / "re.db")
    db.migrate(c2)
    import_csv(c2, out.encode(), mode="replace", dry_run=False)
    assert c2.execute("SELECT COUNT(*) FROM expenses WHERE home_trip = 1").fetchone()[0] == n
    c2.close()
    # A v3 database keeps its flags after the column rename.
    c3 = db.connect(tmp_path / "v3.db")
    for i, sql in enumerate(db.MIGRATIONS[:3], start=1):
        c3.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {i};\nCOMMIT;")
    db.seed(c3)
    cat = c3.execute("SELECT id FROM categories LIMIT 1").fetchone()[0]
    c3.execute("INSERT INTO expenses(name, amount, currency, date, fx_chf_eur, amount_chf, amount_eur, category_id, in_italy) "
               "VALUES ('Pizza', 20, 'EUR', '2026-08-28', 1.07, 18.69, 20, ?, 1)", (cat,))
    c3.commit()
    db.migrate(c3)
    assert c3.execute("SELECT home_trip FROM expenses WHERE name = 'Pizza'").fetchone()[0] == 1
    c3.close()


def test_cashback(conn):
    """Cashback = rate of the payment method x what was paid with it, by payment date."""
    _imported(conn)
    amex = conn.execute("SELECT id FROM payment_methods WHERE name = 'Card A'").fetchone()[0]
    paid_sep = conn.execute(
        "SELECT SUM(amount_chf) FROM expenses WHERE payment_method_id = ? AND date LIKE '2026-09-%'", (amex,)).fetchone()[0]
    assert paid_sep
    assert stats.month_summary(conn, "2026-09", "paid")["cashback"] == 0
    conn.execute("UPDATE payment_methods SET cashback_pct = 1.5 WHERE id = ?", (amex,))
    for basis in ("paid", "spread"):  # earned when you pay, whatever the view
        m = stats.month_summary(conn, "2026-09", basis)
        assert m["cashback"] == pytest.approx(paid_sep * 0.015, abs=0.01)
    row = next(c for c in m["by_card"] if c["name"] == "Card A")
    assert row["cashback"] == pytest.approx(paid_sep * 0.015, abs=0.01)
    ov = stats.overview(conn, "spread", "2026-09", "2026-09")
    assert ov["summary"]["cashback"] == pytest.approx(paid_sep * 0.015, abs=0.01)
    t = stats.cards_table(conn, "2026-09", "2026-09")
    assert t["rows"][0]["cashback"] == pytest.approx(paid_sep * 0.015, abs=0.01)
    assert t["cashback"][0]["name"] == "Card A" and t["cashback"][0]["pct"] == 1.5
    assert t["cashback_total"] == pytest.approx(paid_sep * 0.015, abs=0.01)


def test_overview_day_range(conn):
    """The last N days: only those days count; the per-month figure is the pace of those days."""
    _imported(conn)
    ov = stats.overview(conn, "paid", "2026-09-10", "2026-09-30")
    expected = conn.execute(
        "SELECT SUM(amount_chf) FROM expenses WHERE date BETWEEN '2026-09-10' AND '2026-09-30'").fetchone()[0]
    s = ov["summary"]
    assert ov["months"] == ["2026-09"] and ov["complete_months"] == []
    assert s["total"] == pytest.approx(expected, abs=0.02)
    assert s["avg_basis"] == "pace" and s["days"] == 21
    assert s["avg"] == pytest.approx(expected / 21 * 30.44, abs=0.05)
    # Whole months keep the average over complete months.
    full = stats.overview(conn, "paid", "2026-09", "2026-09")["summary"]
    assert full["avg_basis"] == "months" and full["avg"] == pytest.approx(full["total"], abs=0.02)


def test_overview_day_range_api(logged_in):
    assert logged_in.get("/api/stats/overview", params={"start": "2026-09-23", "end": "2026-10-21"}).status_code == 200
    assert logged_in.get("/api/stats/overview", params={"start": "2026-9-1"}).status_code == 422


def test_trips_as_one_line(conn):
    """Trip expenses can be shown as one line per trip, in the expense list and in the top lists."""
    from app.routes_data import list_expenses
    _imported(conn)
    flat = list_expenses(conn=conn, start="2026-09-01", end="2026-09-30", limit=500, offset=0)
    grouped = list_expenses(conn=conn, start="2026-09-01", end="2026-09-30", limit=500, offset=0, group_trips=True)
    trips = [e for e in grouped["items"] if e.get("kind") == "trip"]
    man = next(t for t in trips if t["name"] == "Trip North 09/2026")
    in_flat = [e for e in flat["items"] if e["trip"] == "Trip North 09/2026"]
    assert man["count"] == len(in_flat) and man["amount_chf"] == pytest.approx(sum(e["amount_chf"] for e in in_flat), abs=0.01)
    assert not any(e["trip_id"] and e.get("kind") != "trip" for e in grouped["items"])
    assert grouped["total"] == flat["total"] - sum(t["count"] for t in trips) + len(trips)
    assert grouped["sum_chf"] == flat["sum_chf"]  # same money, fewer lines
    dates = [e["date"] for e in grouped["items"]]
    assert dates == sorted(dates, reverse=True)
    # Filtering one trip shows its expenses again.
    one = list_expenses(conn=conn, start="2026-09-01", end="2026-09-30", trip_id=man["trip_id"], group_trips=True, limit=500, offset=0)
    assert len(one["items"]) == man["count"] and all(e.get("kind") != "trip" for e in one["items"])
    ov = stats.overview(conn, "paid", "2026-09", "2026-09")
    top = {x["name"]: x for x in ov["top_shops"]}
    assert top["Trip North 09/2026"]["trip_id"] == man["trip_id"]
    assert not any(x["name"] == "SkyHopper" for x in ov["top_shops"] if "trip_id" not in x and x["name"] in {e["name"] for e in in_flat})
    assert any(p.get("trip_id") == man["trip_id"] for p in ov["pareto"])



def test_travel_includes_spending_on_trips(conn):
    """"Without travel" leaves out the Travel category AND anything spent on a trip (a restaurant on holiday),
    but not what's spent on a hometown visit."""
    _imported(conn)
    food = conn.execute("SELECT id FROM categories WHERE name = 'Food'").fetchone()[0]
    west_trip = conn.execute("SELECT id FROM trips WHERE name = 'Trip West 09/2026'").fetchone()[0]
    home_trip = conn.execute("SELECT id FROM trips WHERE name = 'Hometown 08/2026'").fetchone()[0]
    before = stats.overview(conn, "paid", "2026-09", "2026-09")["summary"]
    for name, trip, home, amount in (("Pub", west_trip, 0, 50.0), ("Trattoria", home_trip, 1, 30.0)):
        new_id = conn.insert("expenses", {
            "name": name, "amount": amount, "currency": "CHF", "date": "2026-09-15",
            "fx_chf_eur": 1.07, "amount_chf": amount, "amount_eur": amount * 1.07,
            "category_id": food, "trip_id": trip, "home_trip": home,
        })
        allocation.rebuild(conn, [new_id])
    after = stats.overview(conn, "paid", "2026-09", "2026-09")["summary"]
    assert after["total"] == pytest.approx(before["total"] + 80, abs=0.01)
    assert after["without_travel"] == pytest.approx(before["without_travel"] + 30, abs=0.01)  # only the hometown dinner
    m = stats.month_summary(conn, "2026-09", "paid")["summary"]["this"]
    assert m["without_travel"] == pytest.approx(after["without_travel"], abs=0.01)


def test_trip_spending_shown_as_travel(conn):
    """Charts: a dinner on holiday sits under Travel; on a hometown visit it stays Food. The trip keeps the detail."""
    _imported(conn)
    food = conn.execute("SELECT id FROM categories WHERE name = 'Food'").fetchone()[0]
    west_trip = conn.execute("SELECT id FROM trips WHERE name = 'Trip West 09/2026'").fetchone()[0]
    home_trip = conn.execute("SELECT id FROM trips WHERE name = 'Hometown 08/2026'").fetchone()[0]
    before = stats.overview(conn, "paid", "2026-09", "2026-09")
    for name, trip, home, amount in (("Pub", west_trip, 0, 50.0), ("Trattoria", home_trip, 1, 30.0)):
        new_id = conn.insert("expenses", {
            "name": name, "amount": amount, "currency": "CHF", "date": "2026-09-15",
            "fx_chf_eur": 1.07, "amount_chf": amount, "amount_eur": amount * 1.07,
            "category_id": food, "trip_id": trip, "home_trip": home,
        })
        allocation.rebuild(conn, [new_id])
    after = stats.overview(conn, "paid", "2026-09", "2026-09")
    assert after["by_category"]["Travel"][0] == pytest.approx(before["by_category"]["Travel"][0] + 50, abs=0.01)
    assert after["by_category"]["Food"][0] == pytest.approx(before["by_category"]["Food"][0] + 30, abs=0.01)
    travel_children = {c["name"] for c in next(t for t in after["treemap"] if t["name"] == "Travel")["children"]}
    assert "✈ Trip West 09/2026" in travel_children
    m = {c["name"]: c["value"] for c in stats.month_summary(conn, "2026-09", "paid")["by_category"]}
    assert m["Food"] == pytest.approx(before["by_category"]["Food"][0] + 30, abs=0.01)
    trip = next(t for t in stats.trips_summary(conn)["trips"] if t["name"] == "Trip West 09/2026")
    assert any(c["name"] == "Food" and c["value"] == pytest.approx(50) for c in trip["by_category"])  # real category kept


def test_hotel_category_migration(tmp_path):
    from app import db
    fresh = db.connect(tmp_path / "fresh.db")
    db.migrate(fresh)
    assert fresh.execute("SELECT COUNT(*) FROM categories WHERE name = 'Hotel'").fetchone()[0] == 1
    assert fresh.execute("SELECT COUNT(*) FROM categories").fetchone()[0] > 5  # the seed still ran
    old = db.connect(tmp_path / "old.db")
    old.executescript("BEGIN;\n" + "\n".join(db.MIGRATIONS[:7]) + "\nPRAGMA user_version = 7;\nCOMMIT;")
    db.seed(old)
    old.execute("DELETE FROM categories WHERE name = 'Hotel'")  # a database from before the Hotel category
    old.commit()
    db.migrate(old)
    r = old.execute("SELECT is_travel, essential FROM categories WHERE name = 'Hotel'").fetchone()
    assert tuple(r) == (0, 0)


def test_all_trips_overview(conn):
    """Totals and per day over every trip; the split by category only over trips entered expense by expense."""
    _imported(conn)
    cat = {r[0]: r[1] for r in conn.execute("SELECT name, id FROM categories")}
    trip = conn.insert("trips", {"name": "Coast 07/2026", "country": "IT",
                                 "start_date": "2026-07-10", "end_date": "2026-07-14"})
    for name, c, amount in (("Masseria", "Hotel", 400.0), ("Trattoria", "Food", 60.0), ("Flight", "Transportation", 140.0)):
        new_id = conn.insert("expenses", {
            "name": name, "amount": amount, "currency": "CHF", "date": "2026-07-11",
            "fx_chf_eur": 1.07, "amount_chf": amount, "amount_eur": amount * 1.07,
            "category_id": cat[c], "trip_id": trip, "country": "IT",
        })
        allocation.rebuild(conn, [new_id])
    res = stats.trips_summary(conn)
    hol = res["overview"]["holidays"]
    trips = [t for t in res["trips"] if not t["hometown"] and t["count"]]
    assert hol["trips"] == len(trips) and hol["total"] == pytest.approx(sum(t["value"] for t in trips), abs=0.05)
    assert hol["detailed"] == 1 and hol["detailed_names"] == ["Coast 07/2026"]  # the others are single Travel lines
    by = {c["name"]: c for c in hol["by_category"]}
    assert by["Hotel"]["per_trip"] == 400 and by["Hotel"]["per_day"] == pytest.approx(400 / 5)
    assert by["Food"]["share"] == pytest.approx(10, abs=0.01)
    assert res["overview"]["all"]["trips"] == hol["trips"] + (res["overview"]["hometown"] or {"trips": 0})["trips"]
