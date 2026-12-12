"""Saved expense views settings API: validation, limits and round-trip (Q1)."""
import json

import pytest

from app import db
from app.db.migrations import migration_status
from app.saved_views import MAX_NAME_LENGTH, MAX_SEARCH_LENGTH, MAX_VIEWS, SETTINGS_KEY


def _view(name="Italy 2026", **overrides):
    view = {
        "name": name,
        "filters": {
            "start": "2026-01-01",
            "end": "2026-12-31",
            "category_id": 12345,
            "payment_method_id": 678,
            "trip_id": 42,
            "no_payment_method": False,
            "ids": [3, 1, 4],
            "home_trip": True,
            "country": "IT",
        },
        "search": "groceries",
        "sort": "amount",
        "dir": "asc",
        "group_trips": True,
    }
    view.update(overrides)
    return view


def _put(client, views):
    return client.put("/api/settings/saved-expense-views", json={"views": views})


def _get(client):
    return client.get("/api/settings/saved-expense-views")


def test_empty_by_default(logged_in):
    assert _get(logged_in).status_code == 200
    assert _get(logged_in).json() == {"views": []}


def test_round_trip_trims_name_and_persists(logged_in):
    view = _view(name="  Italy 2026  ")
    r = _put(logged_in, [view])
    assert r.status_code == 200, r.text
    expected = {**view, "name": "Italy 2026"}
    assert r.json() == {"views": [expected]}
    assert _get(logged_in).json() == {"views": [expected]}

    # A different client/session sees the same server-side list.
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as other:
        other.headers.update({"X-App": "1"})
        assert other.post(
            "/api/auth/login", json={"password": "test-password"}
        ).status_code == 200
        assert _get(other).json() == {"views": [expected]}


def test_round_trip_accepts_url_style_filter_values(logged_in):
    """Empty strings and the comma-separated ids used by the Expenses URL work."""
    view = {
        "name": "From URL",
        "filters": {
            "start": "",
            "end": "",
            "category_id": "",
            "payment_method_id": "7",
            "trip_id": "",
            "no_payment_method": "",
            "ids": "10, 11,12",
            "home_trip": "true",
            "country": "",
        },
    }
    r = _put(logged_in, [view])
    assert r.status_code == 200, r.text
    stored = r.json()["views"][0]
    assert stored["filters"] == {
        "start": None,
        "end": None,
        "category_id": None,
        "payment_method_id": 7,
        "trip_id": None,
        "no_payment_method": False,
        "ids": [10, 11, 12],
        "home_trip": True,
        "country": None,
    }
    assert _get(logged_in).json() == {"views": [stored]}


def test_flat_filter_shape_is_accepted(logged_in):
    """Clients may mirror the Expenses query string instead of nesting filters."""
    view = {
        "name": "Flat",
        "start": "2026-02-01",
        "end": "2026-02-28",
        "category_id": "4",
        "no_payment_method": "true",
        "ids": "5,6",
        "home_trip": "",
        "country": "FR",
        "q": "bakery",
        "sort": "name",
        "dir": "asc",
        "group_trips": False,
    }
    r = _put(logged_in, [view])
    assert r.status_code == 200, r.text
    stored = r.json()["views"][0]
    assert stored["start"] == "2026-02-01"
    assert stored["category_id"] == 4
    assert stored["no_payment_method"] is True
    assert stored["ids"] == [5, 6]
    assert stored["home_trip"] is False
    assert stored["q"] == "bakery"
    assert "filters" not in stored
    assert _get(logged_in).json() == {"views": [stored]}


def test_filters_and_flat_keys_cannot_be_mixed(logged_in):
    view = _view()
    view["start"] = "2026-01-01"
    assert _put(logged_in, [view]).status_code == 422


def test_references_need_not_exist(logged_in):
    view = _view()
    view["filters"].update({"category_id": 999999, "payment_method_id": 888888, "trip_id": 777777})
    assert _put(logged_in, [view]).status_code == 200
    assert _get(logged_in).json()["views"][0]["filters"]["category_id"] == 999999


def test_reorder_persists(logged_in):
    a, b = _view("A"), _view("B")
    assert _put(logged_in, [a, b]).status_code == 200
    assert _put(logged_in, [b, a]).status_code == 200
    assert [v["name"] for v in _get(logged_in).json()["views"]] == ["B", "A"]


def test_clear_with_empty_list(logged_in):
    assert _put(logged_in, [_view()]).status_code == 200
    assert _put(logged_in, []).status_code == 200
    assert _get(logged_in).json() == {"views": []}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda views: views + [_view(f"V{i}") for i in range(MAX_VIEWS)],
        lambda views: [{**_view(""), "name": "   "}],
        lambda views: [{**_view("x" * (MAX_NAME_LENGTH + 1))}],
        lambda views: [_view("Same"), _view(" same ")],
        lambda views: [{**_view(), "filters": {"bogus": "value"}}],
        lambda views: [{**_view(), "unknown": 1}],
        lambda views: [{**_view(), "limit": 200}],
        lambda views: [{**_view(), "selected": [1, 2]}],
        lambda views: [{**_view(), "sort": "amount_chf"}],
        lambda views: [{**_view(), "dir": "DESC"}],
        lambda views: [{**_view(), "group_trips": "not-a-boolean"}],
        lambda views: [{**_view(), "search": "x" * (MAX_SEARCH_LENGTH + 1)}],
        lambda views: [{**_view(), "filters": {"start": "this-month"}}],
        lambda views: [{**_view(), "filters": {"end": "2026-13-01"}}],
        lambda views: [{**_view(), "filters": {"start": "20260101"}}],
        lambda views: [{**_view(), "filters": {"start": "2026-W01-1"}}],
        lambda views: [{**_view(), "filters": {"start": "x" * 11}}],
        lambda views: [{**_view(), "filters": {"category_id": "nope"}}],
        lambda views: [{**_view(), "filters": {"country": "x" * 41}}],
        lambda views: [{**_view(), "filters": {"ids": "1,nope"}}],
        lambda views: [{**_view(), "filters": {"ids": list(range(1, 5002))}}],
        lambda views: [{**_view(), "filters": ["not", "an", "object"]}],
        lambda views: "not-a-list",
    ],
    ids=[
        "too-many-views",
        "blank-name",
        "long-name",
        "duplicate-name-case-insensitive",
        "unknown-filter-key",
        "unknown-view-key",
        "pagination-limit-not-saved",
        "selection-state-not-saved",
        "bad-sort",
        "bad-direction",
        "bad-grouping",
        "long-search",
        "relative-date",
        "impossible-date",
        "basic-iso-date",
        "week-date",
        "long-date-string",
        "bad-category-id",
        "long-country",
        "bad-ids-string",
        "too-many-ids",
        "filters-not-object",
        "views-not-list",
    ],
)
def test_invalid_payloads_are_rejected_without_writing(logged_in, mutate):
    assert _put(logged_in, [_view("Keep me")]).status_code == 200
    before = _get(logged_in).json()

    payload = mutate([_view("Other")])
    if isinstance(payload, list):
        body = {"views": payload}
    else:
        body = {"views": payload}
    r = logged_in.put("/api/settings/saved-expense-views", json=body)
    assert r.status_code == 422, r.text
    assert _get(logged_in).json() == before


def test_invalid_second_view_does_not_partially_write(logged_in):
    assert _put(logged_in, [_view("Original")]).status_code == 200
    before = _get(logged_in).json()

    bad = _view("Bad", sort="not-a-sort")
    r = _put(logged_in, [_view("Replacement"), bad])
    assert r.status_code == 422
    assert _get(logged_in).json() == before


def test_malformed_json_is_rejected_without_writing(logged_in):
    assert _put(logged_in, [_view("Original")]).status_code == 200
    before = _get(logged_in).json()

    r = logged_in.put(
        "/api/settings/saved-expense-views",
        content=b'{"views": [{"name": "broken"}',
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 422
    assert _get(logged_in).json() == before


def test_malformed_stored_setting_reads_as_empty(conn):
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?)",
        (SETTINGS_KEY, "{not json"),
    )
    conn.commit()
    from app.saved_views import load_saved_views

    assert load_saved_views(conn) == []


def test_saved_views_do_not_change_schema(conn):
    status = migration_status(conn)
    assert status["current_version"] == status["latest_version"] == len(db.MIGRATIONS)
    assert status["pending"] == []
    # The feature is a settings row, not a new table.
    if conn.dialect.name == "sqlite":
        assert conn.scalar(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='saved_expense_views'"
        ) == 0