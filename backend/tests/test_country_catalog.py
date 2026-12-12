"""Country catalog: migration, validation, ordering, compatibility and bulk clear."""
import json

import pytest

from app.countries import load_catalog


def _put_catalog(client, entries):
    return client.put("/api/settings/countries", json={"countries": entries})


def _catalog(client):
    return client.get("/api/settings/countries").json()["countries"]


def _make_expense(client, name="Shop", country="FR"):
    meta = client.get("/api/meta").json()
    return client.post("/api/expenses", json={
        "name": name,
        "amount": 10,
        "currency": "EUR",
        "date": "2026-10-20",
        "category_id": meta["categories"][0]["id"],
        "country": country,
        "fx_chf_eur": 1.0,
    }).json()


def test_catalog_defaults_and_meta(logged_in):
    c = logged_in
    expected = [
        {"code": "CH", "name": "Switzerland", "quick": True},
        {"code": "FR", "name": "France", "quick": True},
        {"code": "IT", "name": "Italy", "quick": True},
    ]
    assert c.get("/api/settings/countries").json()["countries"] == expected
    meta = c.get("/api/meta").json()
    assert meta["country_catalog"] == expected
    assert meta["known_countries"] == ["CH", "FR", "IT"]
    assert meta["country_names"]["CH"] == "Switzerland"
    assert meta["country_aliases"]["italia"] == "IT"
    # Other is a UI concept, not a catalog entry that could be removed.
    assert all(entry["code"] != "OTHER" for entry in meta["country_catalog"])


def test_known_countries_migrate_on_read(conn):
    conn.execute(
        "INSERT INTO settings(key, value) VALUES ('known_countries', ?)",
        (json.dumps(["IT", "ch", "ONLINE", "IT"]),),
    )
    conn.commit()
    assert load_catalog(conn) == [
        {"code": "IT", "name": "Italy", "quick": True},
        {"code": "CH", "name": "Switzerland", "quick": True},
        {"code": "ONLINE", "name": "ONLINE", "quick": True},
    ]


def test_catalog_validation_and_normalisation(logged_in):
    c = logged_in
    r = _put_catalog(c, [
        {"code": " ch ", "name": "  Switzerland  ", "quick": True},
        {"code": "es", "name": "Spain", "quick": False},
        {"code": "CH", "name": "duplicate is ignored", "quick": False},
        {"code": "ST. JOHN'S", "name": "St John's", "quick": False},
    ])
    assert r.status_code == 200, r.text
    assert r.json()["countries"] == [
        {"code": "CH", "name": "Switzerland", "quick": True},
        {"code": "ES", "name": "Spain", "quick": False},
        {"code": "ST. JOHN'S", "name": "St John's", "quick": False},
    ]
    assert c.get("/api/settings/known-countries").json()["known_countries"] == ["CH"]

    for bad in (
        [{"code": "C", "name": "Too short", "quick": True}],
        [{"code": "ABCDEFGHIJKLM", "name": "Too long", "quick": True}],
        [{"code": "BAD!", "name": "Bad chars", "quick": True}],
        [{"code": "FR", "name": "  ", "quick": True}],
        [{"code": "FR", "name": "x" * 61, "quick": True}],
        [{"code": "FR", "name": "France", "quick": False}],
        [],
    ):
        assert _put_catalog(c, bad).status_code == 422, bad


def test_order_quick_flags_and_rename(logged_in):
    c = logged_in
    entries = [
        {"code": "IT", "name": "Italia", "quick": True},
        {"code": "CH", "name": "Suisse", "quick": False},
        {"code": "ES", "name": "Spain", "quick": True},
    ]
    assert _put_catalog(c, entries).status_code == 200
    assert _catalog(c) == entries
    assert c.get("/api/settings/known-countries").json()["known_countries"] == ["IT", "ES"]
    meta = c.get("/api/meta").json()
    assert meta["known_countries"] == ["IT", "ES"]
    assert meta["country_catalog"] == entries
    assert meta["country_names"]["CH"] == "Suisse"


def test_removal_does_not_touch_expenses(logged_in):
    c = logged_in
    expense = _make_expense(c, country="FR")
    assert _put_catalog(c, [{"code": "CH", "name": "Switzerland", "quick": True}]).status_code == 200
    assert c.get(f"/api/expenses/{expense['id']}").json()["country"] == "FR"
    meta = c.get("/api/meta").json()
    assert meta["countries"] == ["FR"]
    assert meta["country_names"]["FR"] == "France"  # standard name still available


def test_known_countries_put_is_a_quick_view(logged_in):
    c = logged_in
    assert _put_catalog(c, [
        {"code": "CH", "name": "Suisse", "quick": True},
        {"code": "FR", "name": "France", "quick": False},
        {"code": "IT", "name": "Italy", "quick": True},
    ]).status_code == 200
    r = c.put("/api/settings/known-countries", json={"countries": ["fr", "CH"]})
    assert r.status_code == 200
    assert r.json()["known_countries"] == ["FR", "CH"]
    assert _catalog(c) == [
        {"code": "FR", "name": "France", "quick": True},
        {"code": "CH", "name": "Suisse", "quick": True},
        {"code": "IT", "name": "Italy", "quick": False},
    ]
    assert c.get("/api/settings/known-countries").json()["known_countries"] == ["FR", "CH"]


def test_trip_country_is_normalised_server_side(logged_in):
    c = logged_in
    t = c.post("/api/trips", json={"name": "Lazio", "country": "Italia"}).json()
    assert t["country"] == "IT"
    t = c.put(f"/api/trips/{t['id']}", json={"name": "Lazio", "country": "United Kingdom"}).json()
    assert t["country"] == "GB"

    meta = c.get("/api/meta").json()
    e = c.post("/api/expenses", json={
        "name": "Trattoria",
        "amount": 20,
        "currency": "EUR",
        "date": "2026-10-20",
        "category_id": meta["categories"][0]["id"],
        "new_trip": "New trip",
        "country": "francia",
        "fx_chf_eur": 1.0,
    }).json()
    trip = next(x for x in c.get("/api/meta").json()["trips"] if x["id"] == e["trip_id"])
    assert trip["country"] == "FR"


def test_bulk_clear_country_takes_precedence(logged_in):
    c = logged_in
    a = _make_expense(c, "A", "FR")
    b = _make_expense(c, "B", "IT")
    r = c.post("/api/expenses/bulk-update", json={
        "ids": [a["id"], b["id"]],
        "country": "CH",
        "clear_country": True,
    })
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 2}
    assert c.get(f"/api/expenses/{a['id']}").json()["country"] is None
    assert c.get(f"/api/expenses/{b['id']}").json()["country"] is None
    assert c.get("/api/expenses", params={"country": "none"}).json()["total"] == 2

    # Without the flag the normal country update still works.
    assert c.post("/api/expenses/bulk-update", json={
        "ids": [a["id"]], "country": "gb",
    }).json() == {"updated": 1}
    assert c.get(f"/api/expenses/{a['id']}").json()["country"] == "GB"


@pytest.mark.parametrize("code", ["ONLINE", "U.S.A.", "ST_JOHN-1", "A B"])
def test_allowed_code_shapes(logged_in, code):
    r = _put_catalog(logged_in, [{"code": code, "name": "Somewhere", "quick": True}])
    assert r.status_code == 200, r.text
    assert r.json()["countries"][0]["code"] == code