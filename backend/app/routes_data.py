"""Expenses and reference data (categories, payment methods, trips)."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from . import allocation, audit, currencies, fx, fxmeta, gas
from .config import get_settings
from .countries import (
    COUNTRY_ALIASES,
    DEFAULT_COUNTRIES,
    catalog_names,
    country_code,
    load_catalog,
    quick_codes,
    standard_name,
    store_catalog,
)

# Backwards-compatible name for the backend's alias -> code table.
COUNTRY_NAMES = COUNTRY_ALIASES
from .db import Connection, IntegrityError, get_db, now_iso, rows, sync_hometown, today, touch
from .models import (
    BulkUpdate, CategoryIn, CountryCatalogIn, CurrencyConfigIn, DefaultPaymentMethodIn, ExpenseIn, IdList,
    KnownCountriesIn, PaymentMethodIn, TripIn,
)
from .saved_views import SavedViewsIn, load_saved_views, store_saved_views
from .stats import display_amount, display_pair
from .version import get_version

router = APIRouter(prefix="/api")


def known_countries(conn) -> list[str]:
    """Compatibility view: the quick codes of the ordered catalog."""
    return quick_codes(load_catalog(conn))


DEFAULT_PAYMENT_METHOD_KEY = "default_payment_method_id"


def configured_default_payment_method(conn) -> int | None:
    """Raw configured default, even when it points at an archived/deleted method."""
    r = conn.execute(
        "SELECT value FROM settings WHERE key = ?", (DEFAULT_PAYMENT_METHOD_KEY,)
    ).fetchone()
    if not r or r[0] is None:
        return None
    try:
        return int(r[0])
    except (TypeError, ValueError):
        return None


def valid_default_payment_method(conn) -> int | None:
    """The configured default when it still exists and is not archived, else None."""
    pm_id = configured_default_payment_method(conn)
    if pm_id is None:
        return None
    found = conn.execute(
        "SELECT 1 FROM payment_methods WHERE id = ? AND archived = 0", (pm_id,)
    ).fetchone()
    return pm_id if found else None


EXPENSE_SELECT = """
    SELECT e.id, e.name, e.amount, e.currency, e.date, e.fx_chf_eur, e.amount_chf, e.amount_eur, e.category_id,
           c.name AS category, c.color AS category_color, e.notes, e.days, e.covers_from, e.trip_id, t.name AS trip,
           e.payment_method_id, p.name AS payment_method, p.is_card, e.home_trip, e.country, e.client_id,
           e.created_at, e.updated_at, e.deleted_at
    FROM expenses e
    JOIN categories c ON c.id = e.category_id
    LEFT JOIN trips t ON t.id = e.trip_id
    LEFT JOIN payment_methods p ON p.id = e.payment_method_id
"""
SORTS = {"date": "e.date", "name": "LOWER(e.name)", "amount": "e.amount_chf", "category": "c.name",
         "payment_method": "p.name", "trip": "t.name", "created": "e.created_at"}


def _display_ccy(conn, ccy: str | None) -> str:
    """Resolve/validate the requested display currency (default: configured primary)."""
    config = currencies.get_config(conn)
    code = currencies.normalise(ccy) or config["primary"]
    if not currencies.is_enabled(conn, code):
        raise HTTPException(422, "ccy must be one of the enabled currencies: "
                                 + ", ".join(config["enabled"]))
    return code


def _expense_day(value: str, name: str) -> str:
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise HTTPException(422, f"{name} must look like YYYY-MM-DD")
    # Reject ISO basic/week forms that fromisoformat accepts but the API does not.
    if len(value) != 10 or parsed.isoformat() != value:
        raise HTTPException(422, f"{name} must look like YYYY-MM-DD")
    return value


def _stats_category_expr(conn) -> str:
    """SQL mirror of load_facts' trip attribution: non-hometown trip spending counts as Travel."""
    row = conn.execute(
        "SELECT id FROM categories WHERE is_travel = 1 ORDER BY archived, sort, LOWER(name) LIMIT 1"
    ).fetchone()
    if not row:
        return "e.category_id"
    return (f"CASE WHEN e.trip_id IS NOT NULL AND COALESCE(e.home_trip, 0) = 0 "
            f"AND c.is_travel = 0 THEN {int(row[0])} ELSE e.category_id END")


def _allocation_sum(column: str, start: str | None, end: str | None) -> tuple[str, list]:
    """Per-expense amount allocated inside [start, end] (the spread-basis drill-down value)."""
    conds, args = [], []
    if start:
        conds.append("a.day >= ?")
        args.append(start)
    if end:
        conds.append("a.day <= ?")
        args.append(end)
    extra = (" AND " + " AND ".join(conds)) if conds else ""
    # SUM (not COALESCE): a set of allocation rows whose canonical conversion is
    # NULL must stay NULL so the surface can mark it unavailable.
    sql = f"(SELECT SUM(a.{column}) FROM daily_allocation a WHERE a.expense_id = e.id{extra})"
    return sql, args


def _allocation_unavailable_count(start: str | None, end: str | None) -> tuple[str, list]:
    """Allocation rows in the period whose canonical conversion is unavailable."""
    conds, args = [], []
    if start:
        conds.append("a.day >= ?")
        args.append(start)
    if end:
        conds.append("a.day <= ?")
        args.append(end)
    extra = (" AND " + " AND ".join(conds)) if conds else ""
    sql = (f"(SELECT COUNT(*) FROM daily_allocation a WHERE a.expense_id = e.id{extra} "
           "AND (a.amount_chf IS NULL OR a.amount_eur IS NULL))")
    return sql, args


def _allocation_count(start: str | None, end: str | None) -> tuple[str, list]:
    """Number of allocation days inside [start, end], for identity conversions."""
    conds, args = [], []
    if start:
        conds.append("a.day >= ?")
        args.append(start)
    if end:
        conds.append("a.day <= ?")
        args.append(end)
    extra = (" AND " + " AND ".join(conds)) if conds else ""
    sql = f"(SELECT COUNT(*) FROM daily_allocation a WHERE a.expense_id = e.id{extra})"
    return sql, args


def _spread_days(row: dict) -> int:
    """The same capped day count used by allocation.allocate."""
    try:
        days = int(row.get("days") or 1)
    except (TypeError, ValueError):
        days = 1
    return max(1, min(days, 3660))


def _expense(conn, eid: int, *, include_deleted: bool = False) -> dict:
    sql = EXPENSE_SELECT + " WHERE e.id = ?"
    if not include_deleted:
        sql += " AND e.deleted_at IS NULL"
    r = conn.execute(sql, (eid,)).fetchone()
    if not r:
        raise HTTPException(404, "Expense not found")
    item = dict(r)
    fxmeta.mark_canonical(item)
    return item


def _exists(conn, table: str, id_: int | None, label: str) -> None:
    if id_ is not None and not conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (id_,)).fetchone():
        raise HTTPException(422, f"Unknown {label} id {id_}")


def _audit_expense_changes(conn, old_rows: list[dict]) -> None:
    """Record an update for every snapshotted row whose stored values changed."""
    for old in old_rows:
        new = audit.expense_snapshot(conn, old["id"])
        if new is not None and new != old:
            audit.record_expense(conn, "update", old, new)


def _values(conn, body: ExpenseIn, *, exclude_id: int | None = None,
            previous_currency: str | None = None) -> dict:
    currency = currencies.normalise(body.currency)
    if currency != previous_currency:
        try:
            currency = currencies.require_enabled(conn, currency)
        except currencies.CurrencyConfigError as exc:
            raise HTTPException(422, str(exc))
    _exists(conn, "categories", body.category_id, "category")
    _exists(conn, "payment_methods", body.payment_method_id, "payment method")
    trip_id = body.trip_id
    if body.new_trip:
        row = conn.execute("SELECT id FROM trips WHERE LOWER(name) = LOWER(?)", (body.new_trip,)).fetchone()
        trip_id = row[0] if row else conn.insert("trips", {
            "name": body.new_trip,
            "country": country_code(body.country, catalog_names(load_catalog(conn))),
            "hometown": int(body.home_trip),
        })
    _exists(conn, "trips", trip_id, "trip")
    home_trip = body.home_trip
    if trip_id is not None:
        # "Hometown visit" is a property of the trip: ticking it on an expense marks the whole trip (and back).
        current = conn.execute("SELECT hometown FROM trips WHERE id = ?", (trip_id,)).fetchone()[0]
        if bool(current) != bool(home_trip):
            affected = [dict(r) for r in conn.execute(
                "SELECT * FROM expenses WHERE trip_id = ? AND deleted_at IS NULL", (trip_id,)
            )]
            conn.execute("UPDATE trips SET hometown = ? WHERE id = ?", (int(home_trip), trip_id))
            conn.execute(
                "UPDATE expenses SET home_trip = ? WHERE trip_id = ? AND deleted_at IS NULL",
                (int(home_trip), trip_id),
            )
            _audit_expense_changes(
                conn, [old for old in affected if old["id"] != exclude_id]
            )
    day = body.date.isoformat()
    rate, chf, eur = fx.canonical_amounts(
        conn, body.amount, currency, day, chf_eur_rate=body.fx_chf_eur,
    )
    if chf is None or eur is None:
        # Keep the original amount/currency, but make the whole canonical
        # conversion an explicit NULL state rather than a fabricated 1:1.
        rate = chf = eur = None
    covers = body.covers_from.isoformat() if body.covers_from else None
    return {
        "name": body.name, "amount": round(body.amount, 2), "currency": currency, "date": day,
        "fx_chf_eur": rate, "amount_chf": chf, "amount_eur": eur, "category_id": body.category_id,
        "notes": body.notes, "days": body.days if body.days and body.days > 1 else None,
        "covers_from": covers if covers and covers != day else None,
        "trip_id": trip_id, "payment_method_id": body.payment_method_id, "home_trip": int(home_trip),
        "country": (body.country or "").strip().upper()[:40] or None,
    }


# ------------------------------------------------------------------ expenses
@router.get("/expenses")
def list_expenses(
    conn: Connection = Depends(get_db),
    start: str | None = None, end: str | None = None, q: str | None = None,
    category_id: int | None = None, payment_method_id: int | None = None,
    trip_id: int | None = None, home_trip: bool | None = None, country: str | None = None,
    no_payment_method: bool = False,
    ids: str | None = None, sort: str = "date", dir: str = "desc",
    limit: int = Query(100, ge=1, le=5000), offset: int = Query(0, ge=0),
    group_trips: bool = False,
    basis: str | None = None,
    excl_travel: bool = False,
    excl_rent: bool = False,
    ccy: str | None = None,
):
    """Expense list.  ``basis`` adds the comparison population semantics:

    - ``paid``: start/end filter the payment date (the default list behaviour).
    - ``spread``: start/end filter allocation days, like the canonical stats layer.
    - ``category_id`` then matches the stats layer's attributed category (trip spending counts as
      Travel except hometown trips), and ``excl_travel``/``excl_rent`` apply the same exclusions.

    Every row carries ``amount_display``/``amount_alt`` and every response
    ``sum_display``/``sum_alt`` in the requested (enabled) display currency.
    With ``basis`` the rows also carry ``period_amount_display`` plus the legacy
    ``period_amount_chf``/``period_amount_eur`` (the amount that contributes to
    the requested period) and the response carries their sums, so a spread
    drill-down can reconcile with /stats/compare.
    """
    ccy = _display_ccy(conn, ccy)
    display_ccy, alt_ccy = display_pair(conn, ccy)
    if basis is not None:
        if basis not in ("paid", "spread"):
            raise HTTPException(422, "basis must be 'paid' or 'spread'")
        if start is not None:
            _expense_day(start, "start")
        if end is not None:
            _expense_day(end, "end")
        if start and end and start > end:
            raise HTTPException(422, "start must be on or before end")
    stats_cat = _stats_category_expr(conn) if basis else None
    stats_join = f" LEFT JOIN categories tc ON tc.id = {stats_cat}" if stats_cat else ""

    where, args = ["e.deleted_at IS NULL"], []
    if basis == "spread":
        # One EXISTS for both bounds: separate ones could be satisfied by different allocations.
        conds, aargs = [], []
        if start:
            conds.append("a.day >= ?")
            aargs.append(start)
        if end:
            conds.append("a.day <= ?")
            aargs.append(end)
        if conds:
            where.append(
                "EXISTS (SELECT 1 FROM daily_allocation a WHERE a.expense_id = e.id AND "
                + " AND ".join(conds) + ")"
            )
            args += aargs
    else:
        if start:
            where.append("e.date >= ?"); args.append(start)
        if end:
            where.append("e.date <= ?"); args.append(end)
    if q:
        where.append("(LOWER(e.name) LIKE LOWER(?) OR LOWER(e.notes) LIKE LOWER(?))"); args += [f"%{q}%", f"%{q}%"]
    for col, val in (("e.category_id", category_id), ("e.payment_method_id", payment_method_id),
                     ("e.trip_id", trip_id)):
        if val is not None:
            where.append(f"{stats_cat} = ?" if col == "e.category_id" and stats_cat else f"{col} = ?")
            args.append(val)
    if home_trip is not None:
        where.append("e.home_trip = ?"); args.append(int(home_trip))
    if country:
        if country == "none":
            where.append("e.country IS NULL")
        else:
            where.append("e.country = ?"); args.append(country.upper())
    if no_payment_method:
        where.append("e.payment_method_id IS NULL")
    if excl_travel:
        where.append(
            "NOT (c.is_travel = 1 OR (e.trip_id IS NOT NULL AND COALESCE(e.home_trip, 0) = 0))"
        )
    if excl_rent:
        where.append("NOT (c.is_rent = 1)")
    if ids:
        id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()][:5000]
        where.append(f"e.id IN ({','.join('?' * len(id_list)) or 'NULL'})"); args += id_list
    w = (" WHERE " + " AND ".join(where)) if where else ""
    order = SORTS.get(sort, "e.date")
    direction = "ASC" if dir.lower() == "asc" else "DESC"

    # Extra per-row values only in comparison mode; the default list response is unchanged.
    extra_cols, select_args = "", []
    if basis:
        extra_cols = (
            f", {stats_cat} AS stats_category_id, tc.name AS stats_category, "
            "tc.color AS stats_category_color"
        )
        if basis == "paid":
            extra_cols += ", e.amount_chf AS period_amount_chf, e.amount_eur AS period_amount_eur"
        else:
            chf_expr, chf_args = _allocation_sum("amount_chf", start, end)
            eur_expr, eur_args = _allocation_sum("amount_eur", start, end)
            missing_expr, missing_args = _allocation_unavailable_count(start, end)
            count_expr, count_args = _allocation_count(start, end)
            extra_cols += (
                f", {chf_expr} AS period_amount_chf, {eur_expr} AS period_amount_eur"
                f", {missing_expr} AS period_alloc_unavailable, {count_expr} AS period_alloc_days"
            )
            select_args = chf_args + eur_args + missing_args + count_args
    select_sql = EXPENSE_SELECT
    if extra_cols:
        select_sql = select_sql.replace("    FROM expenses e", extra_cols + "\n    FROM expenses e", 1)

    agg_select = "SELECT COUNT(*), COALESCE(SUM(e.amount_chf), 0), COALESCE(SUM(e.amount_eur), 0)"
    agg_args = list(args)
    if basis:
        if basis == "paid":
            period_chf, period_eur = "e.amount_chf", "e.amount_eur"
        else:
            period_chf, chf_args = _allocation_sum("amount_chf", start, end)
            period_eur, eur_args = _allocation_sum("amount_eur", start, end)
            agg_args = chf_args + eur_args + agg_args
        agg_select += f", COALESCE(SUM({period_chf}), 0), COALESCE(SUM({period_eur}), 0)"
    agg = conn.execute(
        agg_select + " FROM expenses e "
        "JOIN categories c ON c.id = e.category_id LEFT JOIN trips t ON t.id = e.trip_id "
        "LEFT JOIN payment_methods p ON p.id = e.payment_method_id" + stats_join + w, agg_args
    ).fetchone()
    sums = {"sum_chf": round(agg[1], 2), "sum_eur": round(agg[2], 2)}
    extra = {}
    if basis:
        extra = {
            "basis": basis, "start": start, "end": end,
            "excl_travel": bool(excl_travel), "excl_rent": bool(excl_rent),
            "period_sum_chf": round(agg[3], 2), "period_sum_eur": round(agg[4], 2),
        }
    all_items = rows(conn.execute(
        f"{select_sql}{stats_join}{w} ORDER BY {order} {direction}, e.id {direction}",
        select_args + args,
    ))
    book = fx.rate_book(conn)
    if all_items and (display_ccy not in ("CHF", "EUR") or alt_ccy not in ("CHF", "EUR")):
        book.prefetch(date.fromisoformat(min(i["date"] for i in all_items)),
                      date.fromisoformat(max(i["date"] for i in all_items)),
                      {c for c in (display_ccy, alt_ccy) if c not in ("CHF", "EUR")})
    unavailable = fxmeta.Unavailable()

    def whole(row: dict, target: str) -> tuple[float | None, dict | None]:
        return fxmeta.display_value(
            book, row["amount"], row["currency"], row["date"], target,
            row["amount_chf"], row["amount_eur"],
        )

    def period(row: dict, target: str) -> tuple[float | None, dict | None]:
        chf = row.get("period_amount_chf")
        eur = row.get("period_amount_eur")
        if basis == "paid":
            original = row["amount"]
            partially_missing = False
        else:
            original = row["amount"] * (row.get("period_alloc_days") or 0) / _spread_days(row)
            partially_missing = bool(row.get("period_alloc_unavailable"))
        # An identity conversion is always available, even when the canonical
        # columns are NULL.  Other conversions are all-or-nothing for a row:
        # a partially known allocation is not presented as a complete amount.
        if target != row["currency"] and partially_missing:
            return None, fxmeta.missing_for(
                row["currency"], target, row["date"],
                None if chf is None else chf, None if eur is None else eur,
            )
        return fxmeta.display_value(
            book, original, row["currency"], row["date"], target, chf, eur,
        )

    for item in all_items:
        item["amount_display"], display_missing = whole(item, display_ccy)
        if display_missing:
            fxmeta.flag_field(item, "amount_display", display_missing)
        if alt_ccy == display_ccy:
            item["amount_alt"] = item["amount_display"]
            alt_missing = display_missing
            if alt_missing:
                fxmeta.flag_field(item, "amount_alt", alt_missing)
        else:
            item["amount_alt"], alt_missing = whole(item, alt_ccy)
            if alt_missing:
                fxmeta.flag_field(item, "amount_alt", alt_missing)
        period_missing = None
        if basis:
            item["period_amount_display"], period_missing = period(item, display_ccy)
            if period_missing:
                fxmeta.flag_field(item, "period_amount_display", period_missing)
            if alt_ccy == display_ccy:
                item["period_amount_alt"] = item["period_amount_display"]
                period_alt_missing = period_missing
                if period_alt_missing:
                    fxmeta.flag_field(item, "period_amount_alt", period_alt_missing)
            else:
                item["period_amount_alt"], period_alt_missing = period(item, alt_ccy)
                if period_alt_missing:
                    fxmeta.flag_field(item, "period_amount_alt", period_alt_missing)
        # The response warning tracks rows unavailable in the requested
        # display currency; alt-only gaps stay visible on the row.
        if display_missing or period_missing:
            unavailable.add_row(item)
    # Each converted total excludes only the rows missing that field; a row
    # with a valid display value still contributes when its alt value is not.
    sums["sum_display"] = round(fxmeta.sum_available(all_items, "amount_display"), 2)
    sums["sum_alt"] = round(fxmeta.sum_available(all_items, "amount_alt"), 2)
    if basis:
        extra["period_sum_display"] = round(fxmeta.sum_available(all_items, "period_amount_display"), 2)
        extra["period_sum_alt"] = round(fxmeta.sum_available(all_items, "period_amount_alt"), 2)
    if sort == "amount":
        # Converted values can be NULL: keep unavailable rows last in both
        # directions instead of comparing None with a float.
        desc = direction == "DESC"
        all_items.sort(
            key=lambda e: (
                (e["amount_display"] is not None) if desc else (e["amount_display"] is None),
                e["amount_display"] if e["amount_display"] is not None else 0.0,
                e["id"],
            ),
            reverse=desc,
        )
    fx_unavailable = unavailable.summary()
    if group_trips and trip_id is None and not ids:
        items = _group_trips(conn, all_items, sort, direction == "DESC")
        return {"items": items[offset:offset + limit], "total": len(items), "expenses": agg[0],
                "fx_unavailable": fx_unavailable, **sums, **extra}
    return {"items": all_items[offset:offset + limit], "total": agg[0], "expenses": agg[0],
            "fx_unavailable": fx_unavailable, **sums, **extra}


def _group_trips(conn, items: list[dict], sort: str, desc: bool) -> list[dict]:
    """One line per trip (with its total) instead of each of its expenses; the other expenses as they are."""
    trips: dict[int, list[dict]] = {}
    out = []
    for e in items:
        if e["trip_id"] is None:
            out.append(e)
        else:
            trips.setdefault(e["trip_id"], []).append(e)
    info = {r["id"]: dict(r) for r in conn.execute("SELECT id, name, country, hometown FROM trips")}
    for tid, exps in trips.items():
        t = info.get(tid, {"name": "?", "country": None, "hometown": 0})
        missing_children = [e for e in exps if e.get("fx_missing")]
        by_cat: dict[str, float] = {}
        for e in exps:
            if e["amount_chf"] is not None:
                by_cat[e["category"]] = by_cat.get(e["category"], 0) + e["amount_chf"]
        main = max(by_cat, key=by_cat.get) if by_cat else exps[0]["category"]
        methods = {e["payment_method"] for e in exps}

        def total_field(field: str) -> tuple[float | None, int]:
            # Aggregate each converted field over the children where that
            # field is available; one missing alt value must not remove an
            # otherwise valid display amount (or vice versa).
            values = [e[field] for e in exps if e.get(field) is not None]
            return (round(sum(values), 2) if values else None), len(values)

        chf, _ = total_field("amount_chf")
        eur, _ = total_field("amount_eur")
        display, _ = total_field("amount_display")
        alt, _ = total_field("amount_alt")
        row = {
            "kind": "trip", "id": -tid, "trip_id": tid, "trip": t["name"], "name": t["name"],
            "date": max(e["date"] for e in exps), "first_date": min(e["date"] for e in exps), "count": len(exps),
            "amount": chf, "currency": "CHF", "amount_chf": chf, "amount_eur": eur,
            "amount_display": display, "amount_alt": alt,
            "category": "Trip",
            "category_color": next((e["category_color"] for e in exps if e["category"] == main),
                                   exps[0]["category_color"]),
            "payment_method": methods.pop() if len(methods) == 1 else "several",
            "country": t["country"] or next((e["country"] for e in exps if e["country"]), None),
            "home_trip": int(bool(t["hometown"])), "days": None, "notes": None,
        }
        if "period_amount_display" in exps[0]:
            row["period_amount_display"], _ = total_field("period_amount_display")
            row["period_amount_alt"], _ = total_field("period_amount_alt")
        for field in ("amount_chf", "amount_eur", "amount_display", "amount_alt",
                      "period_amount_display", "period_amount_alt"):
            if field in row and row[field] is None:
                source = next((e for e in exps if e.get(f"{field}_unavailable")), None)
                fxmeta.flag_field(row, field, source.get("fx_missing") if source else None)
        if missing_children:
            row["incomplete"] = True
            row["fx_unavailable_count"] = len(missing_children)
            first_missing = next((e.get("fx_missing") for e in missing_children if e.get("fx_missing")), None)
            fxmeta.flag_row(row, first_missing)
        out.append(row)
    if sort == "amount":
        out.sort(
            key=lambda e: (
                (e["amount_display"] is not None) if desc else (e["amount_display"] is None),
                e["amount_display"] if e["amount_display"] is not None else 0.0,
                e["date"], e["id"],
            ),
            reverse=desc,
        )
        return out
    keys = {
        "name": lambda e: (e["name"] or "").lower(),
        "category": lambda e: (e["category"] or "").lower(),
        "payment_method": lambda e: (e["payment_method"] or "").lower(),
        "trip": lambda e: (e["trip"] or "").lower(),
        "created": lambda e: e.get("created_at") or e["date"],
    }
    key = keys.get(sort, lambda e: e["date"])
    out.sort(key=lambda e: (key(e), e["date"], e["id"]), reverse=desc)
    return out


def _soft_delete_ids(conn, ids: list[int]) -> list[int]:
    """Move active expenses to the trash, recording one audit entry each."""
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    old_rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM expenses WHERE id IN ({marks}) AND deleted_at IS NULL", ids
    )]
    if not old_rows:
        return []
    deleted_ids = [r["id"] for r in old_rows]
    marks = ",".join("?" * len(deleted_ids))
    conn.execute(
        f"UPDATE expenses SET deleted_at = ? WHERE id IN ({marks})", [now_iso()] + deleted_ids
    )
    conn.execute(f"DELETE FROM daily_allocation WHERE expense_id IN ({marks})", deleted_ids)
    for old in old_rows:
        audit.record_expense(conn, "delete", old, audit.expense_snapshot(conn, old["id"]))
    return deleted_ids


def _restore_ids(conn, ids: list[int]) -> list[int]:
    """Restore trashed expenses; allocation rows are rebuilt from stored fields."""
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    old_rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM expenses WHERE id IN ({marks}) AND deleted_at IS NOT NULL", ids
    )]
    if not old_rows:
        return []
    restored_ids = [r["id"] for r in old_rows]
    marks = ",".join("?" * len(restored_ids))
    conn.execute(f"UPDATE expenses SET deleted_at = NULL WHERE id IN ({marks})", restored_ids)
    allocation.rebuild(conn, restored_ids)
    for old in old_rows:
        audit.record_expense(conn, "restore", old, audit.expense_snapshot(conn, old["id"]))
    return restored_ids


def _permanent_delete_ids(conn, ids: list[int]) -> list[int]:
    """Hard-delete trashed rows.  The final snapshot stays in audit_log."""
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    old_rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM expenses WHERE id IN ({marks}) AND deleted_at IS NOT NULL", ids
    )]
    for old in old_rows:
        audit.record_expense(conn, "delete", old, None)
        conn.execute("DELETE FROM expenses WHERE id = ?", (old["id"],))
    return [r["id"] for r in old_rows]


@router.get("/expenses/trash")
def list_trash(conn: Connection = Depends(get_db)):
    items = rows(conn.execute(
        EXPENSE_SELECT + " WHERE e.deleted_at IS NOT NULL ORDER BY e.deleted_at DESC, e.id DESC"
    ))
    return {"items": items, "total": len(items)}


@router.post("/expenses/trash/empty")
@router.delete("/expenses/trash/empty")
@router.delete("/expenses/trash")
def empty_trash(conn: Connection = Depends(get_db)):
    ids = [r[0] for r in conn.execute("SELECT id FROM expenses WHERE deleted_at IS NOT NULL")]
    deleted = _permanent_delete_ids(conn, ids)
    if deleted:
        touch(conn)
    conn.commit()
    return {"deleted": len(deleted), "ids": deleted}


@router.post("/expenses/bulk-restore")
def bulk_restore(body: IdList, conn: Connection = Depends(get_db)):
    restored = _restore_ids(conn, body.ids)
    if restored:
        touch(conn)
    conn.commit()
    return {"restored": len(restored), "ids": restored}


@router.post("/expenses/{eid}/restore")
def restore_expense(eid: int, conn: Connection = Depends(get_db)):
    if not _restore_ids(conn, [eid]):
        raise HTTPException(404, "Expense not found in trash")
    touch(conn)
    conn.commit()
    return _expense(conn, eid)


@router.delete("/expenses/{eid}/permanent", status_code=204)
def permanent_delete_expense(eid: int, conn: Connection = Depends(get_db)):
    if not _permanent_delete_ids(conn, [eid]):
        raise HTTPException(404, "Expense not found in trash")
    touch(conn)
    conn.commit()


@router.get("/expenses/{eid}/history")
def expense_history(eid: int, conn: Connection = Depends(get_db)):
    items = audit.expense_history(conn, eid)
    exists = conn.execute("SELECT 1 FROM expenses WHERE id = ?", (eid,)).fetchone()
    if not items and not exists:
        raise HTTPException(404, "Expense not found")
    return {
        "expense": _expense(conn, eid, include_deleted=True) if exists else None,
        "items": items,
    }


@router.get("/expenses/{eid}")
def get_expense(eid: int, conn: Connection = Depends(get_db)):
    return _expense(conn, eid)


@router.post("/expenses", status_code=201)
def create_expense(body: ExpenseIn, response: Response, conn: Connection = Depends(get_db)):
    if body.client_id:  # offline sync retry: return the row created the first time
        r = conn.execute("SELECT id FROM expenses WHERE client_id = ?", (body.client_id,)).fetchone()
        if r:
            response.status_code = 200
            return _expense(conn, r[0], include_deleted=True)
    v = _values(conn, body)
    v["client_id"] = body.client_id
    v["id"] = audit.next_expense_id(conn)
    new_id = conn.insert("expenses", v)
    allocation.rebuild(conn, [new_id])
    audit.record_expense(conn, "create", None, audit.expense_snapshot(conn, new_id))
    touch(conn)
    conn.commit()
    return _expense(conn, new_id)


@router.put("/expenses/{eid}")
def update_expense(eid: int, body: ExpenseIn, conn: Connection = Depends(get_db)):
    old = _expense(conn, eid)
    old_snapshot = audit.expense_snapshot(conn, eid)
    if body.fx_chf_eur is None and body.date.isoformat() == old["date"]:
        body.fx_chf_eur = old["fx_chf_eur"]  # keep the original rate unless the date changes
    v = _values(conn, body, exclude_id=eid, previous_currency=old["currency"])
    sets = ", ".join(f"{k} = ?" for k in v)
    conn.execute(f"UPDATE expenses SET {sets}, updated_at = ? WHERE id = ?",
                 list(v.values()) + [now_iso(), eid])
    allocation.rebuild(conn, [eid])
    audit.record_expense(conn, "update", old_snapshot, audit.expense_snapshot(conn, eid))
    touch(conn)
    conn.commit()
    return _expense(conn, eid)


@router.delete("/expenses/{eid}", status_code=204)
def delete_expense(eid: int, conn: Connection = Depends(get_db)):
    """Soft delete: the row moves to Recently deleted and can be restored."""
    if not _soft_delete_ids(conn, [eid]):
        raise HTTPException(404, "Expense not found")
    touch(conn)
    conn.commit()


@router.post("/expenses/bulk-update")
def bulk_update(body: BulkUpdate, conn: Connection = Depends(get_db)):
    sets, args = [], []
    if body.category_id is not None:
        _exists(conn, "categories", body.category_id, "category"); sets.append("category_id = ?"); args.append(body.category_id)
    if body.clear_payment_method:
        sets.append("payment_method_id = NULL")
    elif body.payment_method_id is not None:
        _exists(conn, "payment_methods", body.payment_method_id, "payment method")
        sets.append("payment_method_id = ?"); args.append(body.payment_method_id)
    if body.clear_trip:
        sets.append("trip_id = NULL")
    elif body.trip_id is not None:
        _exists(conn, "trips", body.trip_id, "trip"); sets.append("trip_id = ?"); args.append(body.trip_id)
    if body.home_trip is not None:
        sets.append("home_trip = ?"); args.append(int(body.home_trip))
    if body.clear_country:
        sets.append("country = NULL")
    elif body.country:
        sets.append("country = ?"); args.append(body.country.strip().upper()[:40])
    if not sets:
        raise HTTPException(422, "Nothing to change")
    marks = ",".join("?" * len(body.ids))
    old_rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM expenses WHERE id IN ({marks}) AND deleted_at IS NULL", body.ids
    )]
    n = conn.execute(
        f"UPDATE expenses SET {', '.join(sets)}, updated_at = ? "
        f"WHERE id IN ({marks}) AND deleted_at IS NULL",
        args + [now_iso()] + body.ids,
    ).rowcount
    # Hometown belongs to the trip: setting it on expenses of a trip sets it for the trip (and the other way round).
    trip_ids = [r[0] for r in conn.execute(
        f"SELECT DISTINCT trip_id FROM expenses WHERE id IN ({marks}) AND trip_id IS NOT NULL "
        "AND deleted_at IS NULL", body.ids)]
    selected = set(body.ids)
    siblings: dict[int, dict] = {}
    for tid in trip_ids:
        for row in conn.execute(
            "SELECT * FROM expenses WHERE trip_id = ? AND deleted_at IS NULL", (tid,)
        ):
            if row["id"] not in selected:
                siblings[row["id"]] = dict(row)
    for tid in trip_ids:
        if body.home_trip is not None:
            conn.execute("UPDATE trips SET hometown = ? WHERE id = ?", (int(body.home_trip), tid))
        flag = conn.execute("SELECT hometown FROM trips WHERE id = ?", (tid,)).fetchone()[0]
        conn.execute(
            "UPDATE expenses SET home_trip = ? WHERE trip_id = ? AND deleted_at IS NULL", (flag, tid)
        )
    for old in old_rows:
        audit.record_expense(conn, "update", old, audit.expense_snapshot(conn, old["id"]))
    _audit_expense_changes(conn, list(siblings.values()))
    touch(conn)
    conn.commit()
    return {"updated": n}


@router.post("/expenses/bulk-delete")
def bulk_delete(body: IdList, conn: Connection = Depends(get_db)):
    deleted = _soft_delete_ids(conn, body.ids)
    if deleted:
        touch(conn)
    conn.commit()
    return {"deleted": len(deleted), "ids": deleted}


@router.get("/suggest")
def suggest(name: str, conn: Connection = Depends(get_db)):
    """What you usually do at this shop: last category, payment method, currency and amount."""
    r = conn.execute(
        """SELECT category_id, payment_method_id, currency, amount, home_trip, trip_id, country FROM expenses
           WHERE LOWER(name) = LOWER(?) AND deleted_at IS NULL ORDER BY date DESC, id DESC LIMIT 1""",
        (name.strip(),)
    ).fetchone()
    if not r:
        return {"found": False}
    pm = conn.execute(
        """SELECT payment_method_id FROM expenses
           WHERE LOWER(name) = LOWER(?) AND payment_method_id IS NOT NULL AND deleted_at IS NULL
           ORDER BY date DESC, id DESC LIMIT 1""", (name.strip(),)
    ).fetchone()
    n = conn.execute(
        "SELECT COUNT(*) FROM expenses WHERE LOWER(name) = LOWER(?) AND deleted_at IS NULL",
        (name.strip(),)
    ).fetchone()[0]
    ctry = conn.execute(
        """SELECT country FROM expenses
           WHERE LOWER(name) = LOWER(?) AND country IS NOT NULL AND trip_id IS NULL AND deleted_at IS NULL
           ORDER BY date DESC, id DESC LIMIT 1""", (name.strip(),)
    ).fetchone()
    return {"found": True, "category_id": r["category_id"], "payment_method_id": pm[0] if pm else None,
            "currency": r["currency"], "last_amount": r["amount"], "count": n, "country": ctry[0] if ctry else None}


@router.get("/fx")
def get_fx(date: str | None = None, base: str | None = None, quote: str | None = None,
           conn: Connection = Depends(get_db)):
    day = date or today().isoformat()
    allow_network = get_settings().fx_enabled
    if base is None and quote is None:
        # Historical response: keep its exact shape for existing clients.
        rate, source = fx.get_rate(conn, day, allow_network=allow_network)
        conn.commit()
        return {"date": day, "chf_eur": rate, "source": source}

    base_code = currencies.normalise(base)
    quote_code = currencies.normalise(quote)
    if not base_code or not quote_code:
        raise HTTPException(422, "Both base and quote are required")
    if not currencies.is_supported(base_code):
        raise HTTPException(422, f"Unsupported base currency '{base}'")
    if not currencies.is_supported(quote_code):
        raise HTTPException(422, f"Unsupported quote currency '{quote}'")
    if base_code == quote_code:
        raise HTTPException(422, "The quote currency must differ from the base")

    rate, source = fx.get_rate(
        conn, day, base_code, quote_code, allow_network=allow_network
    )
    conn.commit()
    result = {
        "date": day,
        "base": base_code,
        "quote": quote_code,
        "rate": rate,
        "source": source,
        "available": rate is not None,
    }
    if base_code == "CHF" and quote_code == "EUR":
        # Keep the canonical field alongside the generic one for this pair.
        result["chf_eur"] = rate
    return result


class FxRetryIn(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=5000)


def _missing_canonical(row: dict, chf_key: str = "amount_chf", eur_key: str = "amount_eur") -> bool:
    return row[chf_key] is None or row[eur_key] is None


def _still_unavailable(kind: str, row: dict, name: str | None = None) -> dict:
    return {
        "kind": kind,
        "id": row["id"],
        "name": name if name is not None else row["name"],
        "currency": row["currency"],
        "date": row["date"],
    }


@router.post("/fx/retry")
def retry_fx(body: FxRetryIn | None = None,
             conn: Connection = Depends(get_db),
             fuel: Connection = Depends(gas.get_gas_db)):
    """Recompute rows whose canonical conversion was unavailable.

    Optional ``ids`` restrict the expense rows considered; income and fuel
    rows with NULL canonicals are always retried.  The original amount and
    currency are never changed.  Allocation rows are rebuilt for repaired
    expenses so spread views keep showing them.
    """
    ids = list(dict.fromkeys(body.ids)) if body and body.ids else None
    book = fx.rate_book(conn, allow_network=get_settings().fx_enabled)

    exp_sql = (
        "SELECT * FROM expenses WHERE deleted_at IS NULL "
        "AND (amount_chf IS NULL OR amount_eur IS NULL)"
    )
    exp_args: list[int] = []
    if ids:
        exp_sql += f" AND id IN ({','.join('?' * len(ids))})"
        exp_args = ids
    exp_rows = [dict(r) for r in conn.execute(exp_sql + " ORDER BY id", exp_args)]
    income_rows = [dict(r) for r in conn.execute(
        "SELECT * FROM income WHERE amount_chf IS NULL OR amount_eur IS NULL ORDER BY id"
    )]
    fuel_rows = [dict(r) for r in fuel.execute(
        "SELECT * FROM fillups WHERE total_chf IS NULL OR total_eur IS NULL ORDER BY id"
    )]

    # One provider series per currency/date range instead of one request per
    # row.  After the prefetch, lookups are served from memory/storage.
    all_rows = [*exp_rows, *income_rows, *fuel_rows]
    if all_rows:
        book.prefetch(
            date.fromisoformat(min(r["date"] for r in all_rows)),
            date.fromisoformat(max(r["date"] for r in all_rows)),
            {r["currency"] for r in all_rows} | {"CHF", "EUR"},
        )
    book.allow_network = False

    def canonical(row: dict, amount_key: str = "amount") -> tuple[float, float, float] | None:
        rate, chf, eur = fx.canonical_amounts(
            conn, row[amount_key], row["currency"], row["date"], book=book,
        )
        if chf is None or eur is None:
            return None
        return rate, chf, eur

    expenses_resolved = 0
    repaired_ids: list[int] = []
    still: list[dict] = []
    for row in exp_rows:
        result = canonical(row)
        if result is None:
            still.append(_still_unavailable("expense", row))
            continue
        conn.execute(
            "UPDATE expenses SET fx_chf_eur = ?, amount_chf = ?, amount_eur = ? WHERE id = ?",
            (*result, row["id"]),
        )
        expenses_resolved += 1
        repaired_ids.append(row["id"])
    if repaired_ids:
        allocation.rebuild(conn, repaired_ids)

    income_resolved = 0
    for row in income_rows:
        result = canonical(row)
        if result is None:
            still.append(_still_unavailable("income", row))
            continue
        conn.execute(
            "UPDATE income SET fx_chf_eur = ?, amount_chf = ?, amount_eur = ? WHERE id = ?",
            (*result, row["id"]),
        )
        income_resolved += 1

    fuel_resolved = 0
    for row in fuel_rows:
        result = canonical(row, "total_price")
        if result is None:
            still.append(_still_unavailable("fuel", row, name=f"Fill-up {row['id']}"))
            continue
        fuel.execute(
            "UPDATE fillups SET fx_chf_eur = ?, total_chf = ?, total_eur = ? WHERE id = ?",
            (*result, row["id"]),
        )
        fuel_resolved += 1

    conn.commit()
    fuel.commit()
    return {
        "expenses_resolved": expenses_resolved,
        "income_resolved": income_resolved,
        "fuel_resolved": fuel_resolved,
        "still_unavailable": still,
    }


# ------------------------------------------------------------------ meta
@router.get("/meta")
def meta(conn: Connection = Depends(get_db)):
    last = conn.execute(
        "SELECT payment_method_id FROM expenses WHERE payment_method_id IS NOT NULL "
        "AND deleted_at IS NULL ORDER BY date DESC, id DESC LIMIT 1"
    ).fetchone()
    explicit_default = valid_default_payment_method(conn)
    recent = conn.execute(  # most used currency among the last 10 expenses
        "SELECT currency FROM (SELECT currency FROM expenses WHERE deleted_at IS NULL "
        "ORDER BY date DESC, id DESC LIMIT 10) "
        "GROUP BY currency ORDER BY COUNT(*) DESC LIMIT 1"
    ).fetchone()
    currency_config = currencies.get_config(conn)
    recent_currency = recent["currency"] if recent else None
    default_currency = (
        recent_currency if recent_currency in currency_config["enabled"]
        else currency_config["primary"]
    )
    catalog = load_catalog(conn)
    return {
        "today": today().isoformat(),
        "version": get_version(),
        "categories": rows(conn.execute(
            """SELECT c.*, (SELECT COUNT(*) FROM expenses e
                            WHERE e.category_id = c.id AND e.deleted_at IS NULL) AS count
               FROM categories c ORDER BY c.sort, LOWER(c.name)""")),
        "payment_methods": rows(conn.execute(
            """SELECT p.id, p.name, p.is_card, p.currency, p.cycle_day, p.cashback_pct, p.sort, p.archived, p.reviewed,
                      (SELECT COUNT(*) FROM expenses e
                       WHERE e.payment_method_id = p.id AND e.deleted_at IS NULL) AS count
               FROM payment_methods p ORDER BY p.archived, p.sort, LOWER(p.name)""")),
        "trips": rows(conn.execute(
            """SELECT t.*, (SELECT COUNT(*) FROM expenses e
                       WHERE e.trip_id = t.id AND e.deleted_at IS NULL) AS count,
                      (SELECT MAX(date) FROM expenses e
                       WHERE e.trip_id = t.id AND e.deleted_at IS NULL) AS last_used,
                      (SELECT e.country FROM expenses e
                       WHERE e.trip_id = t.id AND e.country IS NOT NULL AND e.deleted_at IS NULL
                       ORDER BY e.date DESC, e.id DESC LIMIT 1) AS last_country
               FROM trips t
               ORDER BY COALESCE(t.start_date,
                   (SELECT MAX(date) FROM expenses e
                    WHERE e.trip_id = t.id AND e.deleted_at IS NULL)) DESC,
                   LOWER(t.name)""")),
        "names": [r[0] for r in conn.execute(
            "SELECT MIN(name) FROM expenses WHERE deleted_at IS NULL GROUP BY LOWER(name) "
            "ORDER BY COUNT(*) DESC, MAX(date) DESC LIMIT 400")],
        "defaults": {
            "payment_method_id": explicit_default if explicit_default is not None
                                 else (last["payment_method_id"] if last else None),
            "payment_method_is_explicit": explicit_default is not None,
            "currency": default_currency,
        },
        "currencies": currency_config,
        "count": conn.execute(
            "SELECT COUNT(*) FROM expenses WHERE deleted_at IS NULL"
        ).fetchone()[0],
        "first_date": conn.execute(
            "SELECT MIN(date) FROM expenses WHERE deleted_at IS NULL"
        ).fetchone()[0],
        "countries": [r[0] for r in conn.execute(
            "SELECT country FROM expenses WHERE country IS NOT NULL AND deleted_at IS NULL "
            "GROUP BY country ORDER BY COUNT(*) DESC")],
        "known_countries": quick_codes(catalog),
        "country_catalog": catalog,
        "country_names": catalog_names(catalog),
        "country_aliases": COUNTRY_ALIASES,
    }


# ------------------------------------------------------------------ currencies
@router.get("/settings/currencies")
def get_currencies(conn: Connection = Depends(get_db)):
    """The configured primary/secondary currencies and the static catalog."""
    return currencies.get_config(conn)


@router.put("/settings/currencies")
def set_currencies(body: CurrencyConfigIn, conn: Connection = Depends(get_db)):
    """Replace the currency configuration.

    Validation happens before the first write, so a rejected request leaves the
    previous configuration intact.  This endpoint never touches expenses,
    daily_allocation or any FX table: recorded amounts and rates are immutable.
    """
    try:
        result = currencies.store_config(conn, body.primary, body.secondary)
    except currencies.CurrencyConfigError as exc:
        raise HTTPException(422, str(exc))
    conn.commit()
    return result


# ------------------------------------------------------------------ countries (expense form buttons)
@router.get("/settings/countries")
def get_countries(conn: Connection = Depends(get_db)):
    """The full ordered catalog; ``quick`` decides buttons vs the Other panel."""
    return {"countries": load_catalog(conn)}


@router.put("/settings/countries")
def set_countries(body: CountryCatalogIn, conn: Connection = Depends(get_db)):
    catalog = [entry.model_dump() for entry in body.countries]
    store_catalog(conn, catalog)
    touch(conn)
    conn.commit()
    return {"countries": catalog}


# ------------------------------------------------------------------ known countries (compatibility view)
@router.get("/settings/known-countries")
def get_known_countries(conn: Connection = Depends(get_db)):
    return {"known_countries": known_countries(conn)}


@router.put("/settings/known-countries")
def set_known_countries(body: KnownCountriesIn, conn: Connection = Depends(get_db)):
    """Replace the quick list while keeping the other catalog entries (now non-quick)."""
    existing = load_catalog(conn)
    by_code = {entry["code"]: entry for entry in existing}
    wanted = body.countries
    wanted_set = set(wanted)
    catalog = [
        {
            "code": code,
            "name": by_code[code]["name"] if code in by_code else standard_name(code),
            "quick": True,
        }
        for code in wanted
    ]
    catalog += [{**entry, "quick": False} for entry in existing if entry["code"] not in wanted_set]
    store_catalog(conn, catalog)
    touch(conn)
    conn.commit()
    return {"known_countries": wanted}


# ------------------------------------------------------------------ default payment method
@router.get("/settings/default-payment-method")
def get_default_payment_method(conn: Connection = Depends(get_db)):
    """Return the configured setting (even if stale); meta reports the usable value."""
    return {"payment_method_id": configured_default_payment_method(conn)}


@router.put("/settings/default-payment-method")
def set_default_payment_method(body: DefaultPaymentMethodIn, conn: Connection = Depends(get_db)):
    pm_id = body.payment_method_id
    if pm_id is None:
        conn.execute("DELETE FROM settings WHERE key = ?", (DEFAULT_PAYMENT_METHOD_KEY,))
    else:
        row = conn.execute(
            "SELECT archived FROM payment_methods WHERE id = ?", (pm_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(422, f"Unknown payment method id {pm_id}")
        if row[0]:
            raise HTTPException(422, f"Payment method id {pm_id} is archived")
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (DEFAULT_PAYMENT_METHOD_KEY, str(pm_id)),
        )
    touch(conn)
    conn.commit()
    return {"payment_method_id": pm_id}


# ------------------------------------------------------------------ saved expense views
@router.get("/settings/saved-expense-views")
@router.get("/settings/saved-views", include_in_schema=False)
def get_saved_expense_views(conn: Connection = Depends(get_db)):
    """The named Expenses views, in the order chosen by the user."""
    return {"views": load_saved_views(conn)}


@router.put("/settings/saved-expense-views")
@router.put("/settings/saved-views", include_in_schema=False)
def set_saved_expense_views(body: SavedViewsIn, conn: Connection = Depends(get_db)):
    """Replace the whole saved-view list atomically (one settings row)."""
    views = [view.model_dump(mode="json", exclude_unset=True) for view in body.views]
    store_saved_views(conn, views)
    touch(conn)
    conn.commit()
    return {"views": views}


def _trip_before_save(conn, data: dict) -> None:
    """Normalise a trip's country to a code before it is stored."""
    data["country"] = country_code(data.get("country"), catalog_names(load_catalog(conn)))


def _payment_method_before_save(conn, data: dict) -> None:
    """A statement currency defaults to the configured primary when omitted."""
    if not data.get("currency"):
        data["currency"] = currencies.get_config(conn)["primary"]


def _trip_country_to_expenses(conn, trip_id: int, data: dict) -> None:
    """A trip's country becomes the country of its expenses that don't have one yet, and its hometown flag
    applies to all of them."""
    affected = [dict(r) for r in conn.execute(
        "SELECT * FROM expenses WHERE trip_id = ? AND deleted_at IS NULL", (trip_id,)
    )]
    code = data.get("country")
    if code:
        conn.execute(
            "UPDATE expenses SET country = ? WHERE trip_id = ? AND country IS NULL AND deleted_at IS NULL",
            (code, trip_id),
        )
    conn.execute(
        "UPDATE expenses SET home_trip = ? WHERE trip_id = ? AND deleted_at IS NULL",
        (int(bool(data.get("hometown"))), trip_id),
    )
    _audit_expense_changes(conn, affected)


def _crud(table: str, label: str, model, after_save=None, merge_col: str | None = None, hook=None,
          before_save=None):
    """Create/update/delete endpoints for a simple reference table.

    ``before_save(conn, data)`` runs before INSERT/UPDATE, ``hook(conn, id, data)`` after saving.
    """

    def prepare(conn, data: dict) -> None:
        _normalise(data)
        if before_save:
            before_save(conn, data)

    @router.post(f"/{table}", status_code=201, name=f"create_{table}")
    def create(body: model, conn: Connection = Depends(get_db)):  # type: ignore[valid-type]
        data = body.model_dump()
        prepare(conn, data)
        try:
            new_id = conn.insert(table, data)
        except IntegrityError:
            raise HTTPException(409, f"A {label} with that name already exists")
        if hook:
            hook(conn, new_id, data)
        touch(conn)
        conn.commit()
        return dict(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (new_id,)).fetchone())

    @router.put(f"/{table}/{{id_}}", name=f"update_{table}")
    def update(id_: int, body: model, conn: Connection = Depends(get_db)):  # type: ignore[valid-type]
        data = body.model_dump()
        prepare(conn, data)
        if after_save:
            data.update(after_save)
        try:
            n = conn.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in data)} WHERE id = ?",
                             list(data.values()) + [id_]).rowcount
        except IntegrityError:
            raise HTTPException(409, f"A {label} with that name already exists")
        if not n:
            raise HTTPException(404, f"{label} not found")
        if hook:
            hook(conn, id_, data)
        touch(conn)
        conn.commit()
        return dict(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (id_,)).fetchone())

    @router.delete(f"/{table}/{{id_}}", status_code=204, name=f"delete_{table}")
    def delete(id_: int, move_to: int | None = None, conn: Connection = Depends(get_db)):
        affected: list[dict] = []
        if merge_col:
            used = conn.execute(f"SELECT COUNT(*) FROM expenses WHERE {merge_col} = ?", (id_,)).fetchone()[0]
            if move_to is not None:
                _exists(conn, table, move_to, label)
                affected = [dict(r) for r in conn.execute(
                    f"SELECT * FROM expenses WHERE {merge_col} = ?", (id_,)
                )]
                conn.execute(f"UPDATE expenses SET {merge_col} = ? WHERE {merge_col} = ?", (move_to, id_))
            elif used and table == "categories":
                raise HTTPException(409, f"{used} expense(s) use this category: choose one to move them to")
            elif used:
                # Deleting a payment method/trip detaches its expenses; record that change too.
                affected = [dict(r) for r in conn.execute(
                    f"SELECT * FROM expenses WHERE {merge_col} = ?", (id_,)
                )]
        if not conn.execute(f"DELETE FROM {table} WHERE id = ?", (id_,)).rowcount:
            raise HTTPException(404, f"{label} not found")
        _audit_expense_changes(conn, affected)
        touch(conn)
        conn.commit()


def _normalise(data: dict) -> None:
    for k, v in list(data.items()):
        if isinstance(v, bool):
            data[k] = int(v)
        elif hasattr(v, "isoformat"):
            data[k] = v.isoformat()
        elif isinstance(v, str):
            data[k] = v.strip() or None if k != "name" else v.strip()


_crud("categories", "category", CategoryIn, merge_col="category_id")
_crud("payment_methods", "payment method", PaymentMethodIn, after_save={"reviewed": 1},
      merge_col="payment_method_id", before_save=_payment_method_before_save)
_crud("trips", "trip", TripIn, merge_col="trip_id", hook=_trip_country_to_expenses,
      before_save=_trip_before_save)
