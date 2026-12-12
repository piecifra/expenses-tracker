"""Default payment method setting, meta fallback and validation."""


def _pm(c, name):
    return next(p["id"] for p in c.get("/api/meta").json()["payment_methods"] if p["name"] == name)


def _defaults(c):
    return c.get("/api/meta").json()["defaults"]


def _expense(c, name, pm_id, day, category_id):
    r = c.post("/api/expenses", json={
        "name": name, "amount": 10, "currency": "CHF", "date": day,
        "category_id": category_id, "payment_method_id": pm_id,
    })
    assert r.status_code == 201, r.text
    return r.json()


def test_default_payment_method_set_clear_and_meta(logged_in):
    c = logged_in
    cash = _pm(c, "Cash")
    amex = _pm(c, "Card A")

    # Unset: no explicit default, last-used fallback (no expenses yet).
    assert c.get("/api/settings/default-payment-method").json() == {"payment_method_id": None}
    d = _defaults(c)
    assert d["payment_method_id"] is None and d["payment_method_is_explicit"] is False

    # Set the default.
    r = c.put("/api/settings/default-payment-method", json={"payment_method_id": amex})
    assert r.status_code == 200 and r.json() == {"payment_method_id": amex}
    assert c.get("/api/settings/default-payment-method").json() == {"payment_method_id": amex}
    d = _defaults(c)
    assert d["payment_method_id"] == amex and d["payment_method_is_explicit"] is True

    # Clear it again.
    r = c.put("/api/settings/default-payment-method", json={"payment_method_id": None})
    assert r.status_code == 200 and r.json() == {"payment_method_id": None}
    assert c.get("/api/settings/default-payment-method").json() == {"payment_method_id": None}
    d = _defaults(c)
    assert d["payment_method_id"] is None and d["payment_method_is_explicit"] is False


def test_default_payment_method_rejects_unknown_and_archived(logged_in):
    c = logged_in
    cash = _pm(c, "Cash")
    assert c.put("/api/settings/default-payment-method",
                 json={"payment_method_id": 999999}).status_code == 422

    # Archive Cash, then it can no longer be chosen.
    body = {"name": "Cash", "is_card": False, "currency": "CHF", "cycle_day": 1, "archived": True}
    assert c.put(f"/api/payment_methods/{cash}", json=body).status_code == 200
    assert c.put("/api/settings/default-payment-method",
                 json={"payment_method_id": cash}).status_code == 422


def test_meta_explicit_default_overrides_last_used(logged_in):
    c = logged_in
    cash = _pm(c, "Cash")
    amex = _pm(c, "Card A")
    cat = next(x["id"] for x in c.get("/api/meta").json()["categories"] if x["name"] == "Groceries")
    _expense(c, "First", amex, "2026-10-01", cat)
    _expense(c, "Last", cash, "2026-10-02", cat)

    # Unset behaves exactly like today: most recently used method.
    d = _defaults(c)
    assert d["payment_method_id"] == cash and d["payment_method_is_explicit"] is False

    # An explicit default wins over last-used.
    c.put("/api/settings/default-payment-method", json={"payment_method_id": amex})
    d = _defaults(c)
    assert d["payment_method_id"] == amex and d["payment_method_is_explicit"] is True

    # Clearing returns to last-used.
    c.put("/api/settings/default-payment-method", json={"payment_method_id": None})
    d = _defaults(c)
    assert d["payment_method_id"] == cash and d["payment_method_is_explicit"] is False


def test_archived_or_deleted_default_falls_back_silently(logged_in):
    c = logged_in
    cash = _pm(c, "Cash")
    cat = next(x["id"] for x in c.get("/api/meta").json()["categories"] if x["name"] == "Groceries")
    _expense(c, "Last", cash, "2026-10-02", cat)

    # Archive the configured method: meta falls back to last used, setting stays.
    old = c.post("/api/payment_methods", json={"name": "Old card"}).json()
    c.put("/api/settings/default-payment-method", json={"payment_method_id": old["id"]})
    body = {"name": "Old card", "is_card": True, "currency": "CHF", "cycle_day": 1, "archived": True}
    assert c.put(f"/api/payment_methods/{old['id']}", json=body).status_code == 200
    d = _defaults(c)
    assert d["payment_method_id"] == cash and d["payment_method_is_explicit"] is False
    assert c.get("/api/settings/default-payment-method").json() == {"payment_method_id": old["id"]}

    # Delete the configured method: same silent fallback, no broken form.
    temp = c.post("/api/payment_methods", json={"name": "Temporary card"}).json()
    c.put("/api/settings/default-payment-method", json={"payment_method_id": temp["id"]})
    assert c.delete(f"/api/payment_methods/{temp['id']}").status_code == 204
    d = _defaults(c)
    assert d["payment_method_id"] == cash and d["payment_method_is_explicit"] is False
    assert c.get("/api/settings/default-payment-method").json() == {"payment_method_id": temp["id"]}
    assert c.put("/api/settings/default-payment-method",
                 json={"payment_method_id": temp["id"]}).status_code == 422