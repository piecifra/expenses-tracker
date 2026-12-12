"""Shop page, 3-month forecast, alerts and savings goals."""
from __future__ import annotations

import calendar
import json
import statistics
from collections import Counter, defaultdict
from datetime import date, timedelta

from . import fixed as fixed_costs, fx, fxmeta
from .db import Connection, today
from .stats import (
    R, add_months, complete_months, convert_to_ex, data_bounds, display_pair, income_by_month,
    load_facts, month_bounds, months_between,
)

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


# ---------------------------------------------------------------- shop page
def shop_summary(conn: Connection, name: str, ccy: str = "CHF") -> dict:
    """Everything about one shop, by payment date."""
    ccy, _ = display_pair(conn, ccy)
    book = fx.rate_book(conn)
    rows = [dict(r) for r in conn.execute(
        """SELECT e.id, e.name, e.date, e.amount, e.currency, e.amount_chf, e.amount_eur, e.country,
                  e.notes, c.name AS category, c.color, p.name AS pm, t.name AS trip
           FROM expenses e JOIN categories c ON c.id = e.category_id
           LEFT JOIN payment_methods p ON p.id = e.payment_method_id LEFT JOIN trips t ON t.id = e.trip_id
           WHERE LOWER(e.name) = LOWER(?) AND e.deleted_at IS NULL ORDER BY e.date, e.id""",
        (name.strip(),)
    ).fetchall()]
    if not rows:
        return {"found": False, "name": name, "ccy": ccy,
                "fx_unavailable": {"count": 0, "rows": []}}
    first, last = rows[0]["date"], rows[-1]["date"]
    if ccy not in ("CHF", "EUR"):
        book.prefetch(date.fromisoformat(first), date.fromisoformat(last), {ccy})
    unavailable = fxmeta.Unavailable()
    for r in rows:
        r["v"], missing = fxmeta.display_value(
            book, r["amount"], r["currency"], r["date"], ccy,
            r["amount_chf"], r["amount_eur"])
        if missing:
            r["fx_missing"] = missing
            unavailable.add_row(r)
    available = [r for r in rows if r["v"] is not None]
    months = months_between(first[:7], max(last[:7], today().isoformat()[:7]))
    idx = {m: i for i, m in enumerate(months)}
    spend, visits = [0.0] * len(months), [0] * len(months)
    for r in available:
        i = idx[r["date"][:7]]
        spend[i] += r["v"]
        visits[i] += 1
    values = [r["v"] for r in available]
    total = sum(values) if values else None
    cat = Counter(r["category"] for r in rows).most_common(1)[0][0]
    cat_rows = conn.execute(
        """SELECT e.id, e.name, e.amount, e.currency, e.date, e.amount_chf, e.amount_eur
           FROM expenses e JOIN categories c ON c.id = e.category_id
           WHERE c.name = ? AND e.date BETWEEN ? AND ? AND e.deleted_at IS NULL""",
        (cat, first, last),
    ).fetchall()
    cat_values = []
    for r in cat_rows:
        value, missing = fxmeta.display_value(
            book, r["amount"], r["currency"], r["date"], ccy,
            r["amount_chf"], r["amount_eur"])
        if value is None:
            unavailable.add_row(r)
        else:
            cat_values.append(value)
    cat_total = sum(cat_values) if cat_values else None
    all_rows = conn.execute(
        "SELECT id, name, amount, currency, date, amount_chf, amount_eur FROM expenses WHERE deleted_at IS NULL"
    ).fetchall()
    if all_rows and ccy not in ("CHF", "EUR"):
        book.prefetch(date.fromisoformat(min(r["date"] for r in all_rows)),
                      date.fromisoformat(max(r["date"] for r in all_rows)), {ccy})
    by_name: dict[str, float] = defaultdict(float)
    for r in all_rows:
        value, missing = fxmeta.display_value(
            book, r["amount"], r["currency"], r["date"], ccy,
            r["amount_chf"], r["amount_eur"])
        if value is None:
            unavailable.add_row(r)
        else:
            by_name[r["name"].lower()] += value
    rank = (1 + sum(1 for value in by_name.values() if value > total)) if total is not None else None

    def breakdown(key):
        d: dict[str, float] = defaultdict(float)
        for r in available:
            d[r[key] or "—"] += r["v"]
        return [{"name": k, "value": R(x)} for k, x in sorted(d.items(), key=lambda kv: -kv[1])]

    dow = [0] * 7
    for r in available:
        dow[date.fromisoformat(r["date"]).weekday()] += 1
    active = [i for i, n in enumerate(visits) if n]
    recent = []
    for r in reversed(rows[-25:]):
        item = dict(r)
        if item["v"] is None:
            fxmeta.flag_field(item, "v", item.get("fx_missing"))
        recent.append(item)
    result = {
        "found": True, "ccy": ccy, "name": rows[-1]["name"], "category": cat, "color": rows[-1]["color"],
        "first": first, "last": last, "count": len(available), "rows_total": len(rows),
        "total": R(total) if total is not None else None,
        "avg": R(total / len(values)) if total is not None else None,
        "median": R(statistics.median(values)) if values else None,
        "max": R(max(values)) if values else None,
        "per_active_month": R(total / len(active)) if total is not None and active else None,
        "share_of_category": R(100 * total / cat_total) if total is not None and cat_total else None,
        "rank": rank,
        "months": months, "spend": [R(x) for x in spend], "visits": visits,
        "avg_ticket": [R(spend[i] / visits[i]) if visits[i] else None for i in range(len(months))],
        "by_payment_method": breakdown("pm"), "by_country": breakdown("country"),
        "weekdays": {"labels": WEEKDAYS, "visits": dow},
        "recent": recent,
        "fx_unavailable": unavailable.summary(),
    }
    if total is None:
        missing = next((r.get("fx_missing") for r in rows if r.get("fx_missing")), None)
        for field in ("total", "avg", "median", "max", "per_active_month", "share_of_category"):
            fxmeta.flag_field(result, field, missing)
    if unavailable:
        result["incomplete"] = True
    return result


# ---------------------------------------------------------------- forecast
def _occurrences(item: dict, start: date, end: date) -> list[date]:
    """Dates of a fixed cost's next payments between start and end (inclusive)."""
    if not item.get("next_due") or not item.get("period_days"):
        return []
    d = date.fromisoformat(item["next_due"])
    step = timedelta(days=item["period_days"])
    while d < start:
        d += step
    out = []
    while d <= end:
        out.append(d)
        d += step
    return out


def forecast(conn: Connection, ccy: str = "CHF", ahead: int = 3) -> dict:
    """This month and the next `ahead` months: fixed costs on their expected dates, the usual everyday
    spending (average of the last 6 complete months, without fixed costs, travel and rent), costs already
    booked for those days (e.g. a flight paid earlier and spread over the trip), and the usual income."""
    t = today()
    cur = t.isoformat()[:7]
    fixed = fixed_costs.detect(conn, t, ccy)
    fixed_items = fixed["items"]
    fixed_names = fixed["names"]
    unavailable = fxmeta.Unavailable()
    unavailable.merge(fixed)

    # Everyday variable spending: last 6 complete months.
    first, _ = data_bounds(conn)
    past = complete_months([add_months(cur, -k) for k in range(6, 0, -1)], first)
    var_avg = 0.0
    if past:
        lo, hi = month_bounds(past[0])[0], month_bounds(past[-1])[1]
        facts = load_facts(conn, "spread", lo.isoformat(), hi.isoformat(), ccy)
        unavailable.merge(facts)
        var_avg = sum(f.v for f in facts
                      if f.v is not None and f.name.lower() not in fixed_names
                      and not f.travel and not f.is_rent) / len(past)

    inc = income_by_month(conn, month_bounds(add_months(cur, -3))[0].isoformat(),
                          month_bounds(add_months(cur, -1))[1].isoformat(), ccy)
    unavailable.merge(inc)
    income_avg = sum(inc.values()) / len(inc) if inc else None

    out = []
    for k in range(ahead + 1):
        m = add_months(cur, k)
        ms, me = month_bounds(m)
        days_in = calendar.monthrange(ms.year, ms.month)[1]
        start = max(ms, t + timedelta(days=1)) if k == 0 else ms
        items = []
        for it in fixed_items:
            if it.get("typical") is not None:
                for d in _occurrences(it, start, me):
                    items.append({"name": it["name"], "date": d.isoformat(), "amount": it["typical"]})
            if not it.get("period_days") and k > 0 and it.get("monthly") is not None:  # manual fixed cost without a clear rhythm
                items.append({"name": it["name"], "date": None, "amount": it["monthly"]})
        fixed_sum = sum(i["amount"] for i in items)
        # Costs already recorded that fall on these days (spread view), e.g. trips paid in advance.
        booked_facts = load_facts(conn, "spread", start.isoformat(), me.isoformat(), ccy)
        unavailable.merge(booked_facts)
        booked_by_expense: dict[int, dict] = {}
        for f in booked_facts:
            if f.paid_date > t.isoformat() or f.v is None:
                continue
            b = booked_by_expense.setdefault(f.id, {"name": f.name, "amount": 0.0})
            b["amount"] += f.v
        booked = sorted(({"name": b["name"], "amount": R(b["amount"])}
                         for b in booked_by_expense.values() if b["amount"]),
                        key=lambda x: -x["amount"])
        booked_sum = sum(b["amount"] for b in booked)
        remaining_share = (me - start).days / days_in + (1 / days_in) if k == 0 else 1.0
        variable = var_avg * remaining_share
        spent = None
        if k == 0:
            spent_facts = load_facts(conn, "spread", ms.isoformat(), t.isoformat(), ccy)
            unavailable.merge(spent_facts)
            spent = sum(f.v for f in spent_facts if f.v is not None)
        total = (spent or 0) + fixed_sum + variable + booked_sum
        out.append({
            "month": m, "is_current": k == 0, "spent_so_far": R(spent) if spent is not None else None,
            "fixed": R(fixed_sum), "fixed_items": sorted(items, key=lambda i: i["date"] or "9"),
            "variable": R(variable), "booked": R(booked_sum), "booked_items": booked[:10],
            "total": R(total), "income": R(income_avg) if income_avg is not None else None,
            "savings": R(income_avg - total) if income_avg is not None else None,
        })
    return {"ccy": ccy, "months": out, "variable_avg": R(var_avg), "based_on_months": past,
            "fixed_monthly": fixed["monthly_total"], "income_avg": R(income_avg) if income_avg is not None else None,
            "fx_unavailable": unavailable.summary()}


# ---------------------------------------------------------------- alerts
def _dismissed(conn) -> set[str]:
    r = conn.execute("SELECT value FROM settings WHERE key = 'dismissed_alerts'").fetchone()
    return set(json.loads(r[0])) if r and r[0] else set()


def dismiss(conn, key: str) -> None:
    keys = sorted(_dismissed(conn) | {key})[-500:]
    conn.execute("INSERT INTO settings(key, value) VALUES ('dismissed_alerts', ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (json.dumps(keys),))


def alerts(conn: Connection, ccy: str = "CHF") -> list[dict]:
    t = today()
    out: list[dict] = []
    fixed = fixed_costs.detect(conn, t, ccy)
    unavailable = fxmeta.Unavailable()
    unavailable.merge(fixed)
    fixed_summary = fixed.get("fx_unavailable")
    for it in fixed["items"]:
        # A regular payment that changed price.
        prev, last = it.get("prev_amount"), it.get("last_amount")
        if it["source"] == "auto" and prev and last and it.get("typical") is not None \
                and abs(last - prev) > max(1.0, 0.03 * prev) \
                and (t - date.fromisoformat(it["last_paid"])).days <= 60:
            pct = 100 * (last - prev) / prev
            alert = {"key": f"price:{it['name'].lower()}:{it['last_paid']}", "kind": "price", "level": "warn",
                     "title": f"{it['name']} changed price: {prev:.2f} → {last:.2f} ({pct:+.0f}%)",
                     "detail": f"Paid on {it['last_paid']}. Usual amount until now: {it['typical']:.2f}.",
                     "link": f"/shop?name={it['name']}"}
            if it.get("fx_missing"):
                alert["fx_unavailable"] = fixed_summary
            out.append(alert)
        # A regular payment that should have happened but isn't recorded.
        if it.get("next_due") and it.get("period_days") and it.get("typical") is not None:
            due = date.fromisoformat(it["next_due"])
            if due + timedelta(days=10) < t and (t - due).days < it["period_days"]:
                alert = {"key": f"late:{it['name'].lower()}:{it['next_due']}", "kind": "late", "level": "info",
                         "title": f"{it['name']} expected around {it['next_due']} but not recorded",
                         "detail": f"Usually ~{it['typical']:.2f} {it['frequency']}. Forgot to add it, or cancelled?",
                         "link": "/add"}
                if it.get("fx_missing"):
                    alert["fx_unavailable"] = fixed_summary
                out.append(alert)
    # Unusually big payments in the last 45 days, compared with the category's usual amount.
    ccy, _ = display_pair(conn, ccy)
    book = fx.rate_book(conn)
    since = (t - timedelta(days=45)).isoformat()
    year_ago = (t - timedelta(days=365)).isoformat()
    by_cat: dict[int, list[float]] = defaultdict(list)
    year_rows = conn.execute(
        """SELECT e.id, e.name, e.category_id, e.amount, e.currency, e.date, e.amount_chf, e.amount_eur
           FROM expenses e JOIN categories c ON c.id = e.category_id
           WHERE e.date >= ? AND c.is_rent = 0 AND c.is_travel = 0 AND e.deleted_at IS NULL""",
        (year_ago,),
    ).fetchall()
    if year_rows and ccy not in ("CHF", "EUR"):
        book.prefetch(date.fromisoformat(year_ago), date.fromisoformat(t.isoformat()), {ccy})
    for r in year_rows:
        value, missing = fxmeta.display_value(
            book, r["amount"], r["currency"], r["date"], ccy,
            r["amount_chf"], r["amount_eur"])
        if value is None:
            unavailable.add_row(r)
            continue
        by_cat[r["category_id"]].append(value)
    recent_rows = conn.execute(
        """SELECT e.id, e.name, e.date, e.amount, e.currency, e.amount_chf, e.amount_eur,
                  c.name AS category, c.id AS cid
           FROM expenses e JOIN categories c ON c.id = e.category_id
           WHERE e.date >= ? AND c.is_rent = 0 AND c.is_travel = 0 AND e.trip_id IS NULL
                 AND e.deleted_at IS NULL""",
        (since,),
    ).fetchall()
    for r in recent_rows:
        vals = by_cat.get(r["cid"], [])
        if len(vals) < 8:
            continue
        med = statistics.median(vals)
        value, missing = fxmeta.display_value(
            book, r["amount"], r["currency"], r["date"], ccy,
            r["amount_chf"], r["amount_eur"])
        if value is None:
            unavailable.add_row(r)
            continue
        if value > 80 and value > max(4 * med, med + 150):
            out.append({"key": f"big:{r['id']}", "kind": "big", "level": "info",
                        "title": f"Unusual: {r['name']} {value:.2f} on {r['date']}",
                        "detail": f"{r['category']} is usually around {med:.0f}.", "link": f"/expense/{r['id']}"})
    # Budgets this month.
    from .stats import month_summary
    m = month_summary(conn, t.isoformat()[:7], "spread", ccy)
    unavailable.merge(m)
    for b in m["budgets"]:
        if b["status"] in ("over", "risk"):
            out.append({"key": f"budget:{b['category_id']}:{m['month']}:{b['status']}", "kind": "budget",
                        "level": "danger" if b["status"] == "over" else "warn",
                        "title": (f"{b['name']}: over budget by {b['spent'] - b['budget']:.0f}" if b["status"] == "over"
                                  else f"{b['name']}: heading to {b['projection']:.0f} of {b['budget']:.0f}"),
                        "detail": f"Spent {b['spent']:.0f} so far this month.", "link": "/budgets"})
    hidden = _dismissed(conn)
    order = {"danger": 0, "warn": 1, "info": 2}
    return sorted((a for a in out if a["key"] not in hidden), key=lambda a: order[a["level"]])


# ---------------------------------------------------------------- savings goals
def goals_summary(conn: Connection, ccy: str = "CHF") -> list[dict]:
    t = today()
    out = []
    for g in conn.execute("SELECT * FROM goals ORDER BY archived, COALESCE(target_date, '9999'), name").fetchall():
        contrib = [dict(r) for r in conn.execute(
            "SELECT id, date, amount FROM goal_contributions WHERE goal_id = ? ORDER BY date DESC, id DESC", (g["id"],))]
        saved = sum(c["amount"] for c in contrib)
        three_ago = (t - timedelta(days=91)).isoformat()
        pace = sum(c["amount"] for c in contrib if c["date"] > three_ago) / 3  # per month, last 3 months
        left = max(0.0, g["target"] - saved)
        eta = None
        if left == 0:
            eta = "done"
        elif pace > 0:
            eta = (t + timedelta(days=round(30.44 * left / pace))).isoformat()
        need = None
        if g["target_date"] and left > 0:
            months_left = max(1, (date.fromisoformat(g["target_date"]).year - t.year) * 12
                              + date.fromisoformat(g["target_date"]).month - t.month)
            need = left / months_left
        target_display, target_missing = convert_to_ex(conn, g["target"], g["currency"], ccy)
        saved_display, saved_missing = convert_to_ex(conn, saved, g["currency"], ccy)
        row = {
            **dict(g), "saved": R(saved), "left": R(left), "pct": R(min(100, 100 * saved / g["target"])),
            "pace": R(pace), "eta": eta, "need_per_month": R(need) if need is not None else None,
            "on_track": None if need is None else pace >= need * 0.95,
            "target_display": R(target_display) if target_display is not None else None,
            "saved_display": R(saved_display) if saved_display is not None else None,
            "contributions": contrib[:50],
        }
        unavailable = fxmeta.Unavailable()
        if target_missing:
            fxmeta.flag_field(row, "target_display", target_missing)
            unavailable.add("goal", g["id"], g["name"], g["target"], g["currency"],
                            g["target_date"] or today().isoformat())
        if saved_missing:
            fxmeta.flag_field(row, "saved_display", saved_missing)
            unavailable.add("goal", g["id"], g["name"], saved, g["currency"], today().isoformat())
        if target_missing or saved_missing:
            fxmeta.flag_row(row, target_missing or saved_missing)
        if unavailable:
            row["incomplete"] = True
            row["fx_unavailable"] = unavailable.summary()
        out.append(row)
    return out
