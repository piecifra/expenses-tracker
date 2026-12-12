"""Soft delete, trash/restore, audit history and read/report exclusion."""
from __future__ import annotations;

import pytest

from app import audit, db


def _category(client, name="Groceries"):
    return next(c["id"] for c in client.get("/api/meta").json()["categories"] if c["name"] == name)


def _create(client, name="Audit shop", **overrides):
    body = {
        "name": name,
        "amount": 21.65,
        "currency": "CHF",
        "date": "2026-10-20",
        "category_id": _category(client),
        "client_id": overrides.pop("client_id", "offline-audit-1"),
        **overrides,
    }
    r = client.post("/api/expenses", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_soft_delete_restore_permanent_and_history(logged_in):
    c = logged_in
    expense = _create(c, days=3, covers_from="2026-10-20")
    eid = expense["id"]
    before = c.get("/api/stats/month", params={"month": "2026-10", "basis": "paid"}).json()
    before_spread = c.get(
        "/api/stats/month", params={"month": "2026-10", "basis": "spread"}
    ).json()

    assert c.delete(f"/api/expenses/{eid}").status_code == 204
    assert c.get(f"/api/expenses/{eid}").status_code == 404
    assert c.get("/api/expenses").json()["total"] == 0
    assert c.get("/api/meta").json()["count"] == 0
    after = c.get("/api/stats/month", params={"month": "2026-10", "basis": "paid"}).json()
    after_spread = c.get(
        "/api/stats/month", params={"month": "2026-10", "basis": "spread"}
    ).json()
    assert after["total"] == 0 and before["total"] == pytest.approx(21.65)
    assert after_spread["total"] == 0 and before_spread["total"] == pytest.approx(21.65)
    assert c.get("/api/export.csv").text.count("Audit shop") == 0

    trash = c.get("/api/expenses/trash").json()
    assert trash["total"] == 1
    assert trash["items"][0]["id"] == eid
    assert trash["items"][0]["client_id"] == "offline-audit-1"
    assert trash["items"][0]["deleted_at"]

    history = c.get(f"/api/expenses/{eid}/history").json()
    assert [h["action"] for h in history["items"]] == ["create", "delete"]
    deleted = history["items"][-1]
    assert deleted["old"]["client_id"] == "offline-audit-1"
    assert deleted["new"]["deleted_at"]

    restored = c.post(f"/api/expenses/{eid}/restore").json()
    assert restored["client_id"] == "offline-audit-1"
    assert restored["deleted_at"] is None
    assert c.get(f"/api/expenses/{eid}").json()["id"] == eid
    assert c.get("/api/stats/month", params={"month": "2026-10", "basis": "paid"}).json()["total"] == pytest.approx(21.65)
    assert c.get(
        "/api/stats/month", params={"month": "2026-10", "basis": "spread"}
    ).json()["total"] == pytest.approx(21.65)
    history = c.get(f"/api/expenses/{eid}/history").json()
    assert [h["action"] for h in history["items"]] == ["create", "delete", "restore"]
    assert history["items"][-1]["new"]["client_id"] == "offline-audit-1"

    assert c.delete(f"/api/expenses/{eid}").status_code == 204
    assert c.delete(f"/api/expenses/{eid}/permanent").status_code == 204
    assert c.get(f"/api/expenses/{eid}").status_code == 404
    assert c.get("/api/expenses/trash").json()["total"] == 0
    # The audit trail keeps the final snapshot after the row itself is gone.
    history = c.get(f"/api/expenses/{eid}/history").json()
    assert history["expense"] is None
    # The final delete has no new snapshot: it is the permanent, irreversible one.
    assert [h["action"] for h in history["items"]] == [
        "create", "delete", "restore", "delete", "delete",
    ]
    assert history["items"][-1]["old"]["client_id"] == "offline-audit-1"
    assert history["items"][-1]["new"] is None
    assert c.delete(f"/api/expenses/{eid}/permanent").status_code == 404

    # SQLite would otherwise reuse the highest deleted id and merge histories.
    replacement = _create(c, name="Replacement shop", client_id="offline-audit-2")
    assert replacement["id"] > eid
    replacement_history = c.get(f"/api/expenses/{replacement['id']}/history").json()
    assert [h["action"] for h in replacement_history["items"]] == ["create"]
    assert c.get(f"/api/expenses/{eid}/history").json()["items"][-1]["new"] is None


def test_app_allocated_ids_do_not_collide_with_direct_inserts(conn):
    """Explicit app ids must advance PostgreSQL's identity sequence too."""
    category = conn.scalar("SELECT id FROM categories ORDER BY id LIMIT 1")
    allocated = audit.next_expense_id(conn)
    conn.execute(
        "INSERT INTO expenses(id, name, amount, currency, date, fx_chf_eur, "
        "amount_chf, amount_eur, category_id) VALUES (?,?,?,?,?,?,?,?,?)",
        (allocated, "Allocated", 1.0, "CHF", "2026-10-20", 1.07, 1.0, 0.93, category),
    )
    conn.commit()
    direct = conn.insert("expenses", {
        "name": "Direct insert",
        "amount": 2.0,
        "currency": "CHF",
        "date": "2026-10-20",
        "fx_chf_eur": 1.07,
        "amount_chf": 2.0,
        "amount_eur": 1.87,
        "category_id": category,
    })
    conn.commit()
    assert direct > allocated


def test_update_history_and_bulk_delete_restore(logged_in):
    c = logged_in
    a = _create(c, name="History shop", client_id="history-a")
    b = _create(c, name="Bulk shop", client_id="history-b")
    updated = c.put(f"/api/expenses/{a['id']}", json={
        "name": "History shop renamed",
        "amount": 30,
        "currency": "CHF",
        "date": "2026-10-20",
        "category_id": a["category_id"],
        "client_id": "history-a",
        "fx_chf_eur": 1.07,
    })
    assert updated.status_code == 200
    history = c.get(f"/api/expenses/{a['id']}/history").json()["items"]
    assert [h["action"] for h in history] == ["create", "update"]
    assert history[-1]["old"]["name"] == "History shop"
    assert history[-1]["new"]["name"] == "History shop renamed"
    assert history[-1]["new"]["amount_chf"] == pytest.approx(30)

    result = c.post("/api/expenses/bulk-delete", json={"ids": [a["id"], b["id"]]}).json()
    assert result["deleted"] == 2
    assert set(result["ids"]) == {a["id"], b["id"]}
    assert c.get("/api/expenses").json()["total"] == 0
    restored = c.post("/api/expenses/bulk-restore", json={"ids": result["ids"]}).json()
    assert restored["restored"] == 2
    assert c.get("/api/expenses").json()["total"] == 2

    # Empty trash is explicit and removes only trashed rows.
    c.post("/api/expenses/bulk-delete", json={"ids": [a["id"], b["id"]]})
    emptied = c.post("/api/expenses/trash/empty").json()
    assert emptied["deleted"] == 2
    assert c.get("/api/expenses/trash").json()["total"] == 0
    assert c.get("/api/expenses").json()["total"] == 0


def test_trashed_rows_are_excluded_from_search_insights_checks_and_report(logged_in):
    c = logged_in
    active = _create(c, name="Visible shop", client_id="visible-1")
    trashed = _create(c, name="Hidden shop", client_id="hidden-1", amount=99.0)
    assert c.delete(f"/api/expenses/{trashed['id']}").status_code == 204

    assert [e["id"] for e in c.get("/api/expenses", params={"q": "shop"}).json()["items"]] == [active["id"]]
    assert c.get("/api/suggest", params={"name": "Hidden shop"}).json() == {"found": False}
    meta = c.get("/api/meta").json()
    assert "Hidden shop" not in meta["names"] and meta["count"] == 1
    assert c.get("/api/stats/shop", params={"name": "Hidden shop"}).json()["found"] is False
    overview = c.get(
        "/api/stats/overview", params={"start": "2026-10-01", "end": "2026-10-31", "basis": "paid"}
    ).json()
    assert sum(overview["total"]) == pytest.approx(21.65)
    assert all("Hidden shop" not in str(row) for row in overview["top_shops"])
    assert all("Hidden shop" not in str(row) for row in c.get("/api/checks").json())
    report = c.get("/api/report", params={"month": "2026-10"}).text
    assert "Visible shop" in report and "Hidden shop" not in report
    assert c.get("/api/stats/trips").json()["untagged_hometown"] == []
    assert c.get("/api/stats/cards", params={"start": "2026-10", "end": "2026-10"}).status_code == 200

    # Restoring brings the exact same row (including its offline id) back.
    restored = c.post(f"/api/expenses/{trashed['id']}/restore").json()
    assert restored["client_id"] == "hidden-1"
    assert c.get("/api/suggest", params={"name": "Hidden shop"}).json()["found"] is True
    assert c.get("/api/meta").json()["count"] == 2


def test_import_replace_uses_trash_and_audits_new_rows(logged_in):
    from pathlib import Path

    c = logged_in
    old = _create(c, name="Before import", client_id="import-old")
    fixture = Path(__file__).parent / "fixtures" / "sept2026.csv"
    with fixture.open("rb") as fh:
        r = c.post(
            "/api/import",
            files={"file": ("sept2026.csv", fh, "text/csv")},
            data={"mode": "replace", "dry_run": "false"},
        )
    assert r.status_code == 200, r.text
    rep = r.json()
    assert not rep["errors"]

    assert c.get(f"/api/expenses/{old['id']}").status_code == 404
    trash = c.get("/api/expenses/trash").json()
    assert [item["id"] for item in trash["items"]] == [old["id"]]
    assert trash["items"][0]["client_id"] == "import-old"
    history = c.get(f"/api/expenses/{old['id']}/history").json()["items"]
    assert [h["action"] for h in history] == ["create", "delete"]
    assert history[-1]["new"]["deleted_at"]

    live = c.get("/api/expenses", params={"limit": 1}).json()
    assert live["total"] > 0
    new_history = c.get(f"/api/expenses/{live['items'][0]['id']}/history").json()["items"]
    assert [h["action"] for h in new_history] == ["create"]
    assert new_history[0]["old"] is None and new_history[0]["new"]["id"] == live["items"][0]["id"]


def test_trash_and_history_require_existing_rows(logged_in):
    c = logged_in
    assert c.get("/api/expenses/999999/history").status_code == 404
    assert c.post("/api/expenses/999999/restore").status_code == 404
    assert c.delete("/api/expenses/999999/permanent").status_code == 404


def test_v8_to_v9_migration_preserves_realistic_data(tmp_path):
    from app.db.migrations import Migration

    conn = db.connect(tmp_path / "v8.db")
    try:
        for version, sql in enumerate(db.MIGRATIONS[:8], start=1):
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
        conn.execute("INSERT INTO categories(id, name, color) VALUES (1, 'Food', '#111111')")
        conn.execute(
            "INSERT INTO expenses(id, name, amount, currency, date, fx_chf_eur, amount_chf, "
            "amount_eur, category_id, client_id, created_at, updated_at) VALUES "
            "(42, 'Keep me', 12.5, 'CHF', '2026-08-01', 1.07, 12.5, 11.68, 1, "
            "'offline-v8', '2020-01-02T03:04:05', '2020-01-02T03:04:05')"
        )
        conn.execute(
            "INSERT INTO daily_allocation(expense_id, day, amount_chf, amount_eur) "
            "VALUES (42, '2026-08-01', 12.5, 11.68)"
        )
        conn.commit()
        from app import stats

        before_paid = conn.scalar("SELECT SUM(amount_chf) FROM expenses")
        before_spread = conn.scalar("SELECT SUM(amount_chf) FROM daily_allocation")
        result = db.migrate(conn, backup_dir=tmp_path / "backups")
        assert result.applied == list(range(9, len(db.MIGRATIONS) + 1))
        assert result.backup_path is not None and result.backup_path.exists()
        import sqlite3

        backup = sqlite3.connect(result.backup_path)
        try:
            assert backup.execute("PRAGMA user_version").fetchone()[0] == 8
            assert backup.execute(
                "SELECT COUNT(*) FROM pragma_table_info('expenses') WHERE name='deleted_at'"
            ).fetchone()[0] == 0
            assert backup.execute(
                "SELECT client_id FROM expenses WHERE id=42"
            ).fetchone()[0] == "offline-v8"
        finally:
            backup.close()
        row = conn.execute(
            "SELECT id, client_id, created_at, deleted_at FROM expenses WHERE id=42"
        ).fetchone()
        assert tuple(row) == (42, "offline-v8", "2020-01-02T03:04:05", None)
        assert conn.scalar("SELECT COUNT(*) FROM audit_log") == 0
        # v9 only adds metadata: existing totals are exactly what they were on v8.
        assert before_paid == before_spread == 12.5
        assert stats.overview(conn, "paid", "2026-08", "2026-08")["total"][0] == before_paid
        assert stats.overview(conn, "spread", "2026-08", "2026-08")["total"][0] == before_spread
        assert conn.scalar(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='expense_id_seq'"
        ) == 1
        assert conn.scalar("SELECT COUNT(*) FROM expense_id_seq") == 0
    finally:
        conn.close()


def test_dbcopy_table_order_and_checksum_cover_trash_and_audit(tmp_path):
    from app import dbcopy

    conn = db.connect(tmp_path / "copy-source.db")
    try:
        db.migrate(conn)
        category = conn.scalar("SELECT id FROM categories ORDER BY id LIMIT 1")
        conn.execute(
            "INSERT INTO expenses(id, name, amount, currency, date, fx_chf_eur, amount_chf, "
            "amount_eur, category_id, client_id) VALUES "
            "(7, 'Copy me', 9.5, 'CHF', '2026-09-01', 1.07, 9.5, 8.88, ?, 'copy-client')",
            (category,),
        )
        conn.commit()
        tables = dbcopy._ordered(dbcopy._tables(conn), False)
        assert "audit_log" in tables
        assert tables.index("audit_log") > tables.index("expenses")

        audit.record_expense(conn, "create", None, audit.expense_snapshot(conn, 7))
        conn.commit()
        with_audit = dbcopy.checksum(conn, tables)
        conn.execute(
            "INSERT INTO audit_log(entity_type, entity_id, action, old_json, new_json) "
            "VALUES ('expense', 7, 'update', '{}', '{}')"
        )
        assert dbcopy.checksum(conn, tables) != with_audit
        conn.rollback()

        conn.execute("UPDATE expenses SET deleted_at='2026-09-02T00:00:00' WHERE id=7")
        conn.commit()
        assert dbcopy.checksum(conn, tables) != with_audit
        counts = dbcopy.counts(conn, tables)
        assert counts["expenses"] == 1 and counts["audit_log"] == 1
        assert conn.scalar("SELECT client_id FROM expenses WHERE id=7") == "copy-client"
    finally:
        conn.close()


def test_v9_failed_migration_rolls_back_and_keeps_backup(tmp_path):
    from app.db.migrations import MAIN_MIGRATIONS, Migration

    conn = db.connect(tmp_path / "broken-v9.db")
    try:
        for version, sql in enumerate(db.MIGRATIONS[:8], start=1):
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {version};\nCOMMIT;")
        conn.execute("INSERT INTO categories(id, name, color) VALUES (1, 'Food', '#111111')")
        conn.commit()
        bad = [
            *MAIN_MIGRATIONS[:8],
            Migration(9, "broken_v9", "ALTER TABLE expenses ADD COLUMN deleted_at TEXT; "
                                    "INSERT INTO missing_table VALUES (1);"),
        ]
        with pytest.raises(db.MigrationError):
            db.upgrade(conn, bad, backup_dir=tmp_path / "backups")
        assert conn.scalar("SELECT name FROM categories WHERE name='Food'") == "Food"
        assert conn.scalar(
            "SELECT COUNT(*) FROM pragma_table_info('expenses') WHERE name='deleted_at'"
        ) == 0
        assert conn.scalar("PRAGMA user_version") == 8
        assert list((tmp_path / "backups").glob("*-premigrate-v8-*.db"))
    finally:
        conn.close()

def test_indirect_expense_changes_are_audited(logged_in):
    """Trip propagation and category/payment-method merges must not be invisible."""
    c = logged_in
    trip = c.post(
        "/api/trips", json={"name": "Audit trail trip", "country": "IT", "hometown": False}
    ).json()
    a = _create(c, name="Sibling A", client_id="indirect-a", trip_id=trip["id"], home_trip=False)
    _create(c, name="Sibling B", client_id="indirect-b", trip_id=trip["id"], home_trip=True)

    history = c.get(f"/api/expenses/{a['id']}/history").json()["items"]
    assert [h["action"] for h in history] == ["create", "update"]
    assert history[-1]["old"]["home_trip"] == 0
    assert history[-1]["new"]["home_trip"] == 1

    r = c.put(
        f"/api/trips/{trip['id']}",
        json={"name": "Audit trail trip", "country": "FR", "hometown": False},
    )
    assert r.status_code == 200, r.text
    history = c.get(f"/api/expenses/{a['id']}/history").json()["items"]
    assert [h["action"] for h in history] == ["create", "update", "update"]
    assert history[-1]["new"]["country"] == "FR"
    assert history[-1]["new"]["home_trip"] == 0

    old_cat = c.post("/api/categories", json={"name": "Old audit cat", "color": "#111111"}).json()
    new_cat = c.post("/api/categories", json={"name": "New audit cat", "color": "#222222"}).json()
    moved = _create(
        c, name="Moved category", client_id="indirect-cat", category_id=old_cat["id"]
    )
    assert c.delete(
        f"/api/categories/{old_cat['id']}", params={"move_to": new_cat["id"]}
    ).status_code == 204
    history = c.get(f"/api/expenses/{moved['id']}/history").json()["items"]
    assert [h["action"] for h in history] == ["create", "update"]
    assert history[-1]["old"]["category_id"] == old_cat["id"]
    assert history[-1]["new"]["category_id"] == new_cat["id"]

    pm = c.post("/api/payment_methods", json={"name": "Audit temp card"}).json()
    paid = _create(
        c, name="Detached method", client_id="indirect-pm", payment_method_id=pm["id"]
    )
    assert c.delete(f"/api/payment_methods/{pm['id']}").status_code == 204
    history = c.get(f"/api/expenses/{paid['id']}/history").json()["items"]
    assert [h["action"] for h in history] == ["create", "update"]
    assert history[-1]["old"]["payment_method_id"] == pm["id"]
    assert history[-1]["new"]["payment_method_id"] is None


def test_import_hometown_sync_audits_existing_expenses(logged_in):
    """An imported hometown row can update its trip's existing expenses."""
    c = logged_in
    trip = c.post(
        "/api/trips", json={"name": "Audit hometown", "country": "IT", "hometown": False}
    ).json()
    existing = _create(
        c, name="Existing trip expense", client_id="sync-existing",
        trip_id=trip["id"], home_trip=False,
    )
    csv = (
        "Name,Amount,Category,Currency,Date,Trip,Hometown trip\n"
        "Imported home,10.00,Groceries,CHF,2026-11-05,Audit hometown,TRUE\n"
    ).encode()
    r = c.post(
        "/api/import",
        files={"file": ("hometown.csv", csv, "text/csv")},
        data={"mode": "append", "dry_run": "false"},
    )
    assert r.status_code == 200, r.text
    assert not r.json()["errors"]

    history = c.get(f"/api/expenses/{existing['id']}/history").json()["items"]
    assert [h["action"] for h in history] == ["create", "update"]
    assert history[-1]["old"]["home_trip"] == 0
    assert history[-1]["new"]["home_trip"] == 1
    assert history[-1]["new"]["updated_at"] == history[-1]["old"]["updated_at"]

    imported = c.get("/api/expenses", params={"q": "Imported home"}).json()["items"][0]
    new_history = c.get(f"/api/expenses/{imported['id']}/history").json()["items"]
    assert [h["action"] for h in new_history] == ["create"]
    assert new_history[0]["new"]["home_trip"] == 1


def test_offline_retry_does_not_resurrect_trashed_expense(logged_in):
    """An idempotent create retry must not undo a later explicit delete."""
    c = logged_in
    body = {
        "name": "Offline retry",
        "amount": 8.5,
        "currency": "CHF",
        "date": "2026-10-20",
        "category_id": _category(c),
        "client_id": "offline-retry-trashed",
    }
    created = c.post("/api/expenses", json=body)
    assert created.status_code == 201, created.text
    eid = created.json()["id"]
    assert c.delete(f"/api/expenses/{eid}").status_code == 204

    retry = c.post("/api/expenses", json=body)
    assert retry.status_code == 200, retry.text
    assert retry.json()["id"] == eid
    assert retry.json()["client_id"] == "offline-retry-trashed"
    assert retry.json()["deleted_at"]
    # The retry is idempotent but does not resurrect the explicitly deleted row.
    assert c.get("/api/expenses").json()["total"] == 0
    assert [e["id"] for e in c.get("/api/expenses/trash").json()["items"]] == [eid]
    assert [h["action"] for h in c.get(f"/api/expenses/{eid}/history").json()["items"]] == [
        "create", "delete",
    ]
