"""Budgets, fixed costs, card statement check and income."""
import json
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request

from . import currencies
from . import fixed as fixed_costs
from . import fx, fxmeta, stats
from .db import Connection, get_db, now_iso, rows, today, touch
from .models import BudgetsIn, IncomeIn, ShopRuleIn, StatementIn
from .routes_misc import _ccy, cached


def _require_enabled(conn, code: str) -> str:
    try:
        return currencies.require_enabled(conn, code)
    except currencies.CurrencyConfigError as exc:
        raise HTTPException(422, str(exc))

router = APIRouter(prefix="/api")


# ------------------------------------------------------------------ budgets
@router.get("/budgets")
def get_budgets(ccy: str | None = None, conn: Connection = Depends(get_db)):
    return stats.budget_overview(conn, _ccy(conn, ccy))


@router.put("/budgets")
def put_budgets(body: BudgetsIn, conn: Connection = Depends(get_db)):
    """Replace all budgets with the ones sent (amount None = no budget for that category)."""
    old_currencies = {
        r["category_id"]: r["currency"] for r in conn.execute("SELECT category_id, currency FROM budgets")
    }
    old_total_row = conn.execute("SELECT value FROM settings WHERE key = 'budget_total'").fetchone()
    try:
        old_total = json.loads(old_total_row[0]) if old_total_row and old_total_row[0] else None
    except (TypeError, ValueError):
        old_total = None

    # Validate everything before deleting the current rows: a rejected request
    # must leave the stored budgets untouched.  An omitted currency means the
    # configured primary; an existing row may keep a now-disabled currency.
    primary = currencies.get_config(conn)["primary"]
    resolved: list[tuple[int, float, str]] = []
    for b in body.categories:
        if b.amount is None:
            continue
        if not conn.execute("SELECT 1 FROM categories WHERE id = ?", (b.category_id,)).fetchone():
            raise HTTPException(422, f"Unknown category id {b.category_id}")
        old_currency = old_currencies.get(b.category_id)
        currency = currencies.normalise(b.currency) or old_currency or primary
        if currency != old_currency:
            _require_enabled(conn, currency)
        resolved.append((b.category_id, b.amount, currency))
    total_currency = None
    if body.total is not None:
        old_currency = old_total.get("currency") if old_total else None
        total_currency = currencies.normalise(body.total.currency) or old_currency or primary
        if total_currency != old_currency:
            _require_enabled(conn, total_currency)

    conn.execute("DELETE FROM budgets")
    for category_id, amount, currency in resolved:
        conn.execute("INSERT INTO budgets(category_id, amount, currency) VALUES (?,?,?)",
                     (category_id, amount, currency))
    value = json.dumps({"amount": body.total.amount, "currency": total_currency}) if body.total else None
    conn.execute(
        "INSERT INTO settings(key, value) VALUES ('budget_total', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (value,),
    )
    touch(conn)
    conn.commit()
    return stats.budget_overview(conn, total_currency or primary)


# ------------------------------------------------------------------ fixed costs
@router.get("/fixed")
def get_fixed(request: Request, ccy: str | None = None, conn: Connection = Depends(get_db)):
    code = _ccy(conn, ccy)

    def build():
        d = fixed_costs.detect(conn, today(), code)
        d.pop("names")
        d["ccy"] = code
        d["rules"] = rows(conn.execute("SELECT name, fixed FROM shop_rules ORDER BY LOWER(name), name"))
        return d
    return cached(request, conn, build)


@router.put("/shop_rules")
def put_shop_rule(body: ShopRuleIn, conn: Connection = Depends(get_db)):
    name = body.name.strip()
    if body.fixed is None:
        conn.execute("DELETE FROM shop_rules WHERE LOWER(name) = LOWER(?)", (name,))
    else:
        # SQLite's PRIMARY KEY COLLATE NOCASE is a functional LOWER(name)
        # unique index on PostgreSQL, so the conflict target differs.
        conflict = "(LOWER(name))" if conn.dialect.name == "postgresql" else "(name)"
        conn.execute(
            f"INSERT INTO shop_rules(name, fixed) VALUES (?, ?) "
            f"ON CONFLICT {conflict} DO UPDATE SET fixed = excluded.fixed",
            (name, int(body.fixed)),
        )
    touch(conn)
    conn.commit()
    return {"ok": True}


# ------------------------------------------------------------------ card statements
@router.get("/statements")
def get_statements(request: Request, periods: int = 12, conn: Connection = Depends(get_db)):
    return cached(request, conn, lambda: stats.reconcile(conn, max(1, min(periods, 36))))


@router.put("/statements")
def put_statement(body: StatementIn, conn: Connection = Depends(get_db)):
    if not conn.execute("SELECT 1 FROM payment_methods WHERE id = ?", (body.payment_method_id,)).fetchone():
        raise HTTPException(422, "Unknown payment method")
    if body.amount is None:
        conn.execute("DELETE FROM statements WHERE payment_method_id = ? AND period = ?", (body.payment_method_id, body.period))
    else:
        conn.execute(
            """INSERT INTO statements(payment_method_id, period, amount, notes) VALUES (?,?,?,?)
               ON CONFLICT(payment_method_id, period) DO UPDATE SET amount = excluded.amount, notes = excluded.notes""",
            (body.payment_method_id, body.period, body.amount, body.notes),
        )
    touch(conn)
    conn.commit()
    return {"ok": True}


# ------------------------------------------------------------------ income
def _income_values(conn, body: IncomeIn, keep_rate: float | None = None,
                   previous_currency: str | None = None) -> dict:
    currency = (currencies.normalise(body.currency) or currencies.normalise(previous_currency)
                or currencies.get_config(conn)["primary"])
    if currency != previous_currency:
        _require_enabled(conn, currency)
    day = body.date.isoformat()
    rate_override = body.fx_chf_eur or keep_rate
    rate, chf, eur = fx.canonical_amounts(
        conn, body.amount, currency, day, chf_eur_rate=rate_override,
    )
    if chf is None or eur is None:
        rate = chf = eur = None
    return {"name": body.name.strip(), "amount": round(body.amount, 2), "currency": currency, "date": day,
            "fx_chf_eur": rate, "amount_chf": chf, "amount_eur": eur, "notes": (body.notes or "").strip() or None}


def _income_response(row) -> dict:
    item = dict(row)
    fxmeta.mark_canonical(item)
    return item


@router.get("/income")
def list_income(start: str | None = None, end: str | None = None, ccy: str | None = None,
                conn: Connection = Depends(get_db)):
    display, alt = stats.display_pair(conn, _ccy(conn, ccy))
    where, args = [], []
    if start:
        where.append("date >= ?"); args.append(start)
    if end:
        where.append("date <= ?"); args.append(end)
    w = (" WHERE " + " AND ".join(where)) if where else ""
    items = rows(conn.execute(f"SELECT * FROM income{w} ORDER BY date DESC, id DESC", args))
    unavailable = fxmeta.Unavailable()
    if items:
        book = fx.rate_book(conn)
        if display not in ("CHF", "EUR") or alt not in ("CHF", "EUR"):
            book.prefetch(date.fromisoformat(min(r["date"] for r in items)),
                          date.fromisoformat(max(r["date"] for r in items)),
                          {c for c in (display, alt) if c not in ("CHF", "EUR")})
        for item in items:
            item["amount_display"], display_missing = fxmeta.display_value(
                book, item["amount"], item["currency"], item["date"], display,
                item["amount_chf"], item["amount_eur"])
            if display_missing:
                fxmeta.flag_field(item, "amount_display", display_missing)
            if alt == display:
                item["amount_alt"] = item["amount_display"]
                if display_missing:
                    fxmeta.flag_field(item, "amount_alt", display_missing)
            else:
                item["amount_alt"], alt_missing = fxmeta.display_value(
                    book, item["amount"], item["currency"], item["date"], alt,
                    item["amount_chf"], item["amount_eur"])
                if alt_missing:
                    fxmeta.flag_field(item, "amount_alt", alt_missing)
            # Response-level warning follows the requested display field;
            # an alt-only gap remains visible via amount_alt_unavailable.
            if display_missing:
                unavailable.add_row(item, kind="income")
            if item["amount_chf"] is None or item["amount_eur"] is None:
                # Compatibility with package A's write-response marker.
                item["fx_unavailable"] = True
    names = [r[0] for r in conn.execute(
        "SELECT MIN(name) FROM income GROUP BY LOWER(name) ORDER BY COUNT(*) DESC LIMIT 50")]
    return {"items": items, "names": names, "fx_unavailable": unavailable.summary()}


@router.post("/income", status_code=201)
def create_income(body: IncomeIn, conn: Connection = Depends(get_db)):
    v = _income_values(conn, body)
    new_id = conn.insert("income", v)
    touch(conn)
    conn.commit()
    return _income_response(conn.execute("SELECT * FROM income WHERE id = ?", (new_id,)).fetchone())


@router.put("/income/{iid}")
def update_income(iid: int, body: IncomeIn, conn: Connection = Depends(get_db)):
    old = conn.execute("SELECT * FROM income WHERE id = ?", (iid,)).fetchone()
    if not old:
        raise HTTPException(404, "Income not found")
    v = _income_values(
        conn, body,
        keep_rate=old["fx_chf_eur"] if old["date"] == body.date.isoformat() else None,
        previous_currency=old["currency"],
    )
    conn.execute(f"UPDATE income SET {', '.join(f'{k} = ?' for k in v)}, updated_at = ? "
                 "WHERE id = ?", list(v.values()) + [now_iso(), iid])
    touch(conn)
    conn.commit()
    return _income_response(conn.execute("SELECT * FROM income WHERE id = ?", (iid,)).fetchone())


@router.delete("/income/{iid}", status_code=204)
def delete_income(iid: int, conn: Connection = Depends(get_db)):
    if not conn.execute("DELETE FROM income WHERE id = ?", (iid,)).rowcount:
        raise HTTPException(404, "Income not found")
    touch(conn)
    conn.commit()
