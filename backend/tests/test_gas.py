"""Fuel log: import of the sheet's Gas tab, consumption maths, API."""
from pathlib import Path

import pytest

from app import gas

GAS_FIXTURE = Path(__file__).parent / "fixtures" / "gas_sheet.csv"


@pytest.fixture
def gconn(fuel_conn):
    return fuel_conn


def test_complete_amounts():
    assert gas.complete_amounts(33.21, 1.748, None) == (33.21, 1.748, 58.05)
    assert gas.complete_amounts(None, 1.748, 58.05)[0] == pytest.approx(33.21, abs=0.01)
    assert gas.complete_amounts(33.21, None, 58.05)[1] == pytest.approx(1.748, abs=0.001)
    with pytest.raises(ValueError):
        gas.complete_amounts(33.21, None, None)


def test_import_sheet(gconn, conn):
    rep = gas.import_csv(gconn, conn, GAS_FIXTURE.read_bytes(), mode="replace", dry_run=False)
    assert not rep["errors"], rep["errors"]
    assert rep["imported"] == 29
    w = " ".join(rep["warnings"])
    assert "partial" in w and "60398" not in w  # the 8.70 l top-up on 3 July is detected
    assert "month first" in w  # 09/06/2026 read as 6 September
    d = {r["odometer"]: r for r in gconn.execute("SELECT * FROM fillups")}
    assert d[60398]["full_tank"] == 0 and d[60440]["full_tank"] == 1
    assert d[63516]["date"] == "2026-09-06"
    assert d[52203]["date"] == "2026-01-05"  # out of order in the sheet: kept, with a warning
    again = gas.import_csv(gconn, conn, GAS_FIXTURE.read_bytes(), mode="append", dry_run=False)
    assert again["imported"] == 0 and again["skipped_duplicates"] == 29


def test_consumption(gconn, conn):
    gas.import_csv(gconn, conn, GAS_FIXTURE.read_bytes(), mode="replace", dry_run=False)
    res = gas.compute(gconn, "CHF")
    legs = {(x["from_km"], x["to_km"]): x for x in res["legs"]}
    # A stretch is measured with the litres put in at its END (they refill what was burned).
    leg = legs[(47060, 47824)]
    assert leg["km"] == 764 and not leg["estimated"]
    assert leg["l_per_100km"] == pytest.approx(100 * 34.60 / 764, abs=0.01)
    assert leg["km_per_l"] == pytest.approx(764 / 34.60, abs=0.01)
    assert leg["cost_per_km"] == pytest.approx(58.96 / 764, abs=0.0001)
    # The partial top-up (level not known) is merged into the next full tank: 8.70 + 31.09 l over 59654 -> 60440.
    assert not any(k[1] == 60398 for k in legs)
    merged = legs[(59654, 60440)]
    assert merged["km"] == 786 and merged["fills"] == 2
    assert merged["l_per_100km"] == pytest.approx(100 * (8.70 + 31.09) / 786, abs=0.01)
    # The latest fill-up opens a stretch that is still in progress: no numbers for it yet.
    assert res["legs"][0]["to_km"] == 65137
    assert res["current"]["from_km"] == 65137 and res["current"]["level"] == 1
    assert res["current"]["liters_in_tank"] == 40 and res["current"]["range_km"] > 600
    s = res["summary"]
    total_l = sum(r["liters"] for r in res["fillups"]) - 33.21  # all litres after the first fill-up
    assert s["km"] == 65137 - 47060
    assert s["l_per_100km"] == pytest.approx(100 * total_l / (65137 - 47060), abs=0.01)
    assert 4 < s["l_per_100km"] < 6
    assert s["fillups"] == 29
    eur = gas.compute(gconn, "EUR")
    assert eur["summary"]["cost_per_km"] != s["cost_per_km"]


def test_tank_level_and_size(gconn, conn):
    """Partial fills with a known level: the tank size turns them into (estimated) stretches."""
    def add(d, km, liters, full=True, lvl=None):
        v = gas.row_values(conn, d, km, liters, 2.0, None, "CHF", full, None, 1.0, lvl)
        gconn.execute(f"INSERT INTO fillups({','.join(v)}) VALUES ({','.join('?' * len(v))})", list(v.values()))
    add("2026-01-01", 1000, 40)
    add("2026-01-10", 1400, 10, full=False, lvl=0.5)   # used: 10 + (1 - 0.5) x 40 = 30 l over 400 km
    add("2026-01-20", 1800, 35)                        # used: 35 + (0.5 - 1) x 40 = 15 l over 400 km
    res = gas.compute(gconn, "CHF")
    a, b = sorted(res["legs"], key=lambda x: x["to_km"])
    assert a["estimated"] and a["liters"] == pytest.approx(30) and a["l_per_100km"] == pytest.approx(7.5)
    assert b["estimated"] and b["liters"] == pytest.approx(15) and b["l_per_100km"] == pytest.approx(3.75)
    assert res["summary"]["l_per_100km"] == pytest.approx(100 * 45 / 800, abs=0.01)  # = all the litres after the first fill
    gas.set_tank_size(gconn, 50)
    res = gas.compute(gconn, "CHF")
    assert sorted(res["legs"], key=lambda x: x["to_km"])[0]["liters"] == pytest.approx(10 + 0.5 * 50)
    add("2026-01-25", 1900, 60)
    assert "tank holds" in gas.compute(gconn, "CHF")["fillups"][0]["warning"]


def test_gas_api(logged_in):
    c = logged_in
    assert c.get("/api/gas").json()["fillups"] == []
    r = c.post("/api/gas", json={"date": "2026-10-01", "odometer": 1000, "liters": 40, "price_per_liter": 1.9})
    assert r.status_code == 201 and r.json()["total_price"] == 76.0
    r = c.post("/api/gas", json={"date": "2026-10-10", "odometer": 1800, "total_price": 60, "price_per_liter": 2.0, "currency": "EUR"})
    assert r.status_code == 201 and r.json()["liters"] == 30
    fid = r.json()["id"]
    res = c.get("/api/gas").json()
    leg = res["legs"][0]
    assert (leg["from_km"], leg["to_km"], leg["km"]) == (1000, 1800, 800) and leg["l_per_100km"] == pytest.approx(3.75)
    assert res["current"]["from_km"] == 1800 and res["tank_liters"] == 40
    assert c.put("/api/gas/settings", json={"tank_liters": 45}).json() == {"tank_liters": 45}
    assert c.put("/api/gas/settings", json={"tank_liters": 0}).status_code == 422
    r = c.post("/api/gas", json={"date": "2026-10-12", "odometer": 1850, "liters": 10, "price_per_liter": 2,
                                 "full_tank": False, "level_after": 0.75})
    assert r.status_code == 201 and r.json()["level_after"] == 0.75
    assert c.delete(f"/api/gas/{r.json()['id']}").status_code == 204
    assert c.post("/api/gas", json={"date": "2026-10-11", "odometer": 1900, "liters": 5}).status_code == 422
    r = c.put(f"/api/gas/{fid}", json={"date": "2026-10-10", "odometer": 1800, "liters": 32, "total_price": 64, "currency": "EUR"})
    assert r.json()["price_per_liter"] == 2.0
    files = {"file": ("gas.csv", GAS_FIXTURE.read_bytes(), "text/csv")}
    dry = c.post("/api/gas/import", files=files, data={"mode": "replace", "dry_run": "true"}).json()
    assert dry["imported"] == 29 and len(c.get("/api/gas").json()["fillups"]) == 2
    c.post("/api/gas/import", files=files, data={"mode": "replace", "dry_run": "false"})
    assert len(c.get("/api/gas").json()["fillups"]) == 29
    assert c.get("/api/gas/export.csv").text.startswith("Date,Km")
    assert c.get("/api/gas/backup.db").status_code == 200
    first = c.get("/api/gas").json()["fillups"][-1]
    assert c.delete(f"/api/gas/{first['id']}").status_code == 204
    assert len(c.get("/api/gas").json()["fillups"]) == 28


def test_currency_column(gconn, conn):
    """The sheet's Gas tab now has a Currency column (EUR so far)."""
    text = GAS_FIXTURE.read_text().splitlines()
    out = [text[0].replace(",Type,", ",Currency,")]
    for line in text[1:]:
        cells = line.split(",")
        cells[5] = "EUR"
        out.append(",".join(cells))
    rep = gas.import_csv(gconn, conn, "\n".join(out).encode(), mode="replace", dry_run=False)
    assert rep["imported"] == 29
    assert {r[0] for r in gconn.execute("SELECT DISTINCT currency FROM fillups")} == {"EUR"}
    res = gas.compute(gconn, "EUR")
    assert res["summary"]["total_spent"] == pytest.approx(sum(r["total_price"] for r in res["fillups"]), abs=0.01)
