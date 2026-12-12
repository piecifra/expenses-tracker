import pytest

from app import auth

from .conftest import FIXTURE


def test_login_required(client):
    assert client.get("/api/meta").status_code == 401
    assert client.get("/api/health").status_code == 200
    assert client.post("/api/auth/login", json={"password": "nope"}).status_code == 403  # no X-App header
    assert client.post("/api/auth/login", json={"password": "nope"}, headers={"X-App": "1"}).status_code == 401
    assert client.get("/api/auth/me").json() == {"logged_in": False}


def test_health_and_ready(client):
    health = client.get("/api/health")
    assert health.status_code == 200 and health.json()["ok"] is True and health.json()["version"]
    ready = client.get("/api/ready")
    assert ready.status_code == 200 and ready.json()["ok"] is True


def test_ready_fails_when_database_is_down(client, monkeypatch):
    from app import db

    database = db.get_database()

    def boom():
        raise RuntimeError("cannot connect to postgresql://user:secret@db/expenses")

    monkeypatch.setattr(type(database), "connect", boom)
    r = client.get("/api/ready")
    assert r.status_code == 503
    assert r.json()["ok"] is False
    assert "secret" not in r.text  # never leak connection details


def test_token_tamper():
    tok = auth.make_token()
    assert auth.valid_token(tok)
    payload, sig = tok.rsplit(".", 1)
    assert not auth.valid_token(payload + "." + sig[:-2] + "xx")
    assert not auth.valid_token("garbage")


def test_password_hash_roundtrip():
    h = auth.hash_password("s3cret", iterations=1000)
    assert "$" not in h
    assert auth._check_hash("s3cret", h) and not auth._check_hash("other", h)


def test_csrf_header_required(logged_in):
    logged_in.headers.pop("X-App")
    r = logged_in.post("/api/expenses", json={})
    assert r.status_code == 403


def _cat(c, name):
    return next(x["id"] for x in c.get("/api/meta").json()["categories"] if x["name"] == name)


def test_expense_lifecycle(logged_in):
    c = logged_in
    groceries = _cat(c, "Groceries")
    meta = c.get("/api/meta").json()
    pm = next(p["id"] for p in meta["payment_methods"] if p["name"] == "Card A")
    body = {"name": "Alpine Market", "amount": 21.65, "currency": "CHF", "date": "2026-10-20", "category_id": groceries,
            "payment_method_id": pm, "client_id": "abc-123"}
    r = c.post("/api/expenses", json=body)
    assert r.status_code == 201, r.text
    e = r.json()
    assert e["payment_method"] == "Card A" and e["is_card"] == 1 and e["amount_chf"] == 21.65
    # Offline retry with the same client_id returns the same row.
    r2 = c.post("/api/expenses", json=body)
    assert r2.status_code == 200 and r2.json()["id"] == e["id"]

    # EUR with a manual rate, spread over 4 days.
    eur = c.post("/api/expenses", json={"name": "Hotel", "amount": 400, "currency": "EUR", "date": "2026-10-01",
                                        "category_id": _cat(c, "Travel"), "fx_chf_eur": 1.0, "days": 4,
                                        "covers_from": "2026-10-30", "new_trip": "Test trip 10/2026"}).json()
    assert eur["amount_chf"] == pytest.approx(400) and eur["trip"] == "Test trip 10/2026"
    m = c.get("/api/stats/month", params={"month": "2026-10", "basis": "spread"}).json()
    assert m["total"] == pytest.approx(21.65 + 200)  # Oct 30-31 only
    nov = c.get("/api/stats/month", params={"month": "2026-11", "basis": "spread"}).json()
    assert nov["total"] == pytest.approx(200)
    paid = c.get("/api/stats/month", params={"month": "2026-10", "basis": "paid"}).json()
    assert paid["total"] == pytest.approx(421.65)

    # Update keeps the stored rate when the date is unchanged.
    upd = dict(body, amount=30)
    r = c.put(f"/api/expenses/{e['id']}", json=upd)
    assert r.json()["amount_chf"] == 30

    # Bulk edit + list filters.
    shopping = _cat(c, "Shopping")
    assert c.post("/api/expenses/bulk-update", json={"ids": [e["id"], eur["id"]], "category_id": shopping}).json() == {"updated": 2}
    lst = c.get("/api/expenses", params={"category_id": shopping}).json()
    assert lst["total"] == 2 and lst["sum_chf"] == pytest.approx(430)

    s = c.get("/api/suggest", params={"name": "alpine market"}).json()
    assert s["found"] and s["payment_method_id"] == pm

    assert c.delete(f"/api/expenses/{e['id']}").status_code == 204
    assert c.get(f"/api/expenses/{e['id']}").status_code == 404


def test_etag(logged_in):
    r1 = logged_in.get("/api/stats/overview")
    tag = r1.headers["etag"]
    assert logged_in.get("/api/stats/overview", headers={"If-None-Match": tag}).status_code == 304


def test_etag_changes_with_new_code(logged_in, monkeypatch):
    """After an update the browser must get the new answer, not "304, keep your old copy"."""
    from app import routes_misc
    tag = logged_in.get("/api/stats/month").headers["etag"]
    monkeypatch.setattr(routes_misc, "CODE_VERSION", "new-version")
    r = logged_in.get("/api/stats/month", headers={"If-None-Match": tag})
    assert r.status_code == 200 and r.headers["etag"] != tag
    assert set(r.json()["summary"]) == {"this", "prev", "prev_full"}


def test_import_export_roundtrip(logged_in):
    c = logged_in
    files = {"file": ("export.csv", FIXTURE.read_bytes(), "text/csv")}
    dry = c.post("/api/import", files=files, data={"mode": "replace", "dry_run": "true"}).json()
    assert dry["imported"] == 49 and dry["dry_run"]
    assert c.get("/api/meta").json()["count"] == 0
    real = c.post("/api/import", files=files, data={"mode": "replace", "dry_run": "false"}).json()
    assert real["imported"] == 49
    exported = c.get("/api/export.csv")
    assert exported.status_code == 200 and exported.text.startswith("Name,Amount")
    again = c.post("/api/import", files={"file": ("e.csv", exported.content, "text/csv")},
                   data={"mode": "append", "dry_run": "false"}).json()
    assert again["skipped_duplicates"] == 49 and again["imported"] == 0

    # Every payment method has its own column (cards, bank accounts, cash), whatever its statement-check flag.
    pms = {p["name"]: p for p in c.get("/api/meta").json()["payment_methods"]}
    assert "Card G" in pms and pms["Card G"]["is_card"] == 1
    r = c.put(f"/api/payment_methods/{pms['Card G']['id']}",
              json={"name": "Card G", "is_card": False, "currency": "CHF", "cycle_day": 1})
    assert r.status_code == 200 and r.json()["is_card"] == 0
    t = c.get("/api/stats/cards", params={"start": "2026-09", "end": "2026-09"}).json()
    assert {"Card G", "Card A", "Bank B", "Cash"} <= set(t["methods"])
    rec = c.get("/api/statements").json()
    assert "Card G" not in {k["name"] for k in rec["cards"]}  # left out of the statement check only
    # Merge one payment method into another.
    rp = pms["Card D"]["id"]
    assert c.delete(f"/api/payment_methods/{rp}", params={"move_to": pms["Card C"]["id"]}).status_code == 204
    assert c.get("/api/expenses", params={"payment_method_id": rp}).json()["total"] == 0

    for path in ("/api/stats/overview?basis=paid", "/api/stats/trips", "/api/stats/cards", "/api/stats/month?month=2026-09"):
        assert c.get(path).status_code == 200, path


def test_category_delete_needs_target(logged_in):
    c = logged_in
    c.post("/api/import", files={"file": ("e.csv", FIXTURE.read_bytes(), "text/csv")}, data={"mode": "replace", "dry_run": "false"})
    charity = _cat(c, "Charity")
    assert c.delete(f"/api/categories/{charity}").status_code == 204  # unused
    food = _cat(c, "Food")
    assert c.delete(f"/api/categories/{food}").status_code == 409
    other = c.post("/api/categories", json={"name": "Eating out", "color": "#ff0000"}).json()
    assert c.delete(f"/api/categories/{food}", params={"move_to": other["id"]}).status_code == 204
    assert c.get("/api/expenses", params={"category_id": other["id"]}).json()["total"] > 0


def test_payment_method_cashback(logged_in):
    c = logged_in
    pm = c.post("/api/payment_methods", json={"name": "Cashback card", "cashback_pct": 1.25}).json()
    assert pm["cashback_pct"] == 1.25
    assert c.post("/api/payment_methods", json={"name": "Too much", "cashback_pct": 50}).status_code == 422
    meta = c.get("/api/meta").json()
    assert next(p for p in meta["payment_methods"] if p["id"] == pm["id"])["cashback_pct"] == 1.25
    cat = meta["categories"][0]["id"]
    r = c.post("/api/expenses", json={"name": "Shop", "amount": 200, "currency": "CHF", "date": "2026-10-02",
                                      "category_id": cat, "payment_method_id": pm["id"], "fx_chf_eur": 1.07})
    assert r.status_code == 201
    s = c.get("/api/stats/month", params={"month": "2026-10"}).json()
    assert s["cashback"] == 2.5


def test_check_no_country(logged_in):
    c = logged_in
    meta = c.get("/api/meta").json()
    cat = meta["categories"][0]["id"]
    r = c.post("/api/expenses", json={"name": "Tapas", "amount": 20, "currency": "EUR", "date": "2026-10-02",
                                      "category_id": cat, "new_trip": "Capital 10/2026", "fx_chf_eur": 1.07})
    assert r.status_code == 201
    checks = {x["kind"]: x for x in c.get("/api/checks").json()}
    assert "no_country" in checks and "Capital 10/2026" in checks["no_country"]["hint"]


def test_check_shop_variants(logged_in):
    c = logged_in
    meta = c.get("/api/meta").json()
    cat = meta["categories"][0]["id"]
    for name in ("Market", "Parking Market", "Markets"):
        r = c.post("/api/expenses", json={"name": name, "amount": 2.5, "currency": "CHF",
                                          "date": "2026-10-02", "category_id": cat, "fx_chf_eur": 1.07})
        assert r.status_code == 201
    checks = {x["kind"]: x for x in c.get("/api/checks").json()}
    assert "shop_variants" in checks
    hint = checks["shop_variants"]["hint"]
    assert "Market" in hint and "Parking Market" in hint and "Markets" in hint
    assert len(checks["shop_variants"]["expense_ids"]) == 3


def test_known_countries(logged_in):
    c = logged_in
    # Default: CH / FR / IT, also in meta.
    assert c.get("/api/settings/known-countries").json()["known_countries"] == ["CH", "FR", "IT"]
    assert c.get("/api/meta").json()["known_countries"] == ["CH", "FR", "IT"]

    # Customise: normalised (trimmed, uppercased, de-duplicated).
    r = c.put("/api/settings/known-countries", json={"countries": ["ch", "ES ", " gr", "ch", "online"]})
    assert r.json()["known_countries"] == ["CH", "ES", "GR", "ONLINE"]
    assert c.get("/api/settings/known-countries").json()["known_countries"] == ["CH", "ES", "GR", "ONLINE"]
    assert c.get("/api/meta").json()["known_countries"] == ["CH", "ES", "GR", "ONLINE"]

    # Validation: no empty list, no empty codes.
    assert c.put("/api/settings/known-countries", json={"countries": []}).status_code == 422
    assert c.put("/api/settings/known-countries", json={"countries": ["  "]}).status_code == 422


def test_no_password_mode(tmp_path, monkeypatch):
    """With no APP_PASSWORD / APP_PASSWORD_HASH set, every endpoint is open — no cookie needed."""
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    monkeypatch.delenv("APP_PASSWORD_HASH", raising=False)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "open.db"))
    monkeypatch.setenv("GAS_DB_PATH", str(tmp_path / "gas.db"))
    from app.config import get_settings
    get_settings.cache_clear()
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        c.headers.update({"X-App": "1"})
        assert c.get("/api/auth/me").json() == {"logged_in": True}
        assert c.get("/api/meta").status_code == 200  # no cookie, still allowed
        assert c.post("/api/auth/login", json={"password": "anything"}).json() == {"ok": True}
    get_settings.cache_clear()
