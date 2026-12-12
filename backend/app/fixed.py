"""Fixed costs: payments that come back at a regular interval with a similar amount (rent, bills, subscriptions).

Detection works per shop name over the last two years:
- the typical gap between payments is about a month, 2 months, a quarter, half a year or a year
- most gaps are close to that typical gap
- the amounts are similar (spread at most 35% of the average)
- the last payment is recent enough that the cost still seems active
Your corrections (Fixed costs page) always win over the detection.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date, timedelta

from . import currencies, fx, fxmeta
from .db import Connection

FREQS = [  # name, min gap, max gap (days), months per payment
    ("monthly", 25, 36, 1),
    ("every 2 months", 54, 68, 2),
    ("quarterly", 80, 100, 3),
    ("half-yearly", 165, 200, 6),
    ("yearly", 340, 390, 12),
]
DAYS_PER_MONTH = 30.44


def rules(conn: Connection) -> dict[str, int]:
    return {r[0].lower(): r[1] for r in conn.execute("SELECT name, fixed FROM shop_rules")}


def detect(conn: Connection, today: date, ccy: str = "CHF", book: fx.RateBook | None = None) -> dict:
    ccy = currencies.normalise(ccy) or currencies.get_config(conn)["primary"]
    book = book or fx.rate_book(conn)
    since = (today - timedelta(days=760)).isoformat()
    raw = conn.execute(
        """SELECT e.id, e.name, e.date, e.amount, e.currency, e.amount_chf, e.amount_eur,
                  c.name AS category, c.color
           FROM expenses e JOIN categories c ON c.id = e.category_id
           WHERE e.date >= ? AND e.date <= ? AND e.deleted_at IS NULL ORDER BY e.date""",
        (since, today.isoformat())
    ).fetchall()
    if raw and ccy not in ("CHF", "EUR"):
        book.prefetch(date.fromisoformat(since), today, {ccy})
    unavailable = fxmeta.Unavailable()
    shops: dict[str, dict] = {}
    for r in raw:
        key = r["name"].lower()
        s = shops.setdefault(key, {
            "name": r["name"], "days": {}, "category": r["category"], "color": r["color"],
            "has_missing": False, "missing_count": 0, "fx_missing": None,
        })
        s["name"], s["category"], s["color"] = r["name"], r["category"], r["color"]  # latest spelling / category
        value, missing = fxmeta.display_value(
            book, r["amount"], r["currency"], r["date"], ccy,
            r["amount_chf"], r["amount_eur"])
        if value is None:
            unavailable.add_row(r)
            s["has_missing"] = True
            s["missing_count"] += 1
            s["fx_missing"] = s["fx_missing"] or missing
            # Several payments on one day count as one.  Keep a known part if
            # another payment that day converted, but mark the shop incomplete.
            s["days"].setdefault(r["date"], None)
        elif r["date"] in s["days"] and s["days"][r["date"]] is not None:
            s["days"][r["date"]] += value
        else:
            s["days"][r["date"]] = value

    overrides = rules(conn)
    fixed, excluded = [], []
    for key, s in shops.items():
        days = sorted(s["days"])
        amounts_all = [s["days"][d] for d in days]
        amounts = [v for v in amounts_all if v is not None]
        dates = [date.fromisoformat(d) for d in days]
        gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
        freq = None
        if gaps:
            med = statistics.median(gaps)
            for name, lo, hi, months in FREQS:
                if lo <= med <= hi:
                    regular = sum(1 for g in gaps if abs(g - med) <= 0.4 * med) / len(gaps)
                    enough = len(dates) >= (3 if months <= 3 else 2)
                    active = (today - dates[-1]).days <= med * 1.5 + 10
                    if amounts:
                        mean = statistics.fmean(amounts)
                        cv = statistics.pstdev(amounts) / mean if mean > 0 else 9
                        if len(dates) == 2:  # one gap only: the two amounts must be almost equal
                            cv = cv if cv <= 0.08 else 9
                        amount_ok = cv <= 0.35
                    else:
                        # Dates still prove the recurrence; the converted values
                        # stay unavailable rather than being replaced by 1:1.
                        amount_ok = True
                    if enough and regular >= 0.7 and amount_ok and active:
                        freq = (name, med, months)
                    break
        rule = overrides.get(key)
        typical = statistics.median(amounts[-3:]) if amounts else None
        if freq:
            period = freq[1]
            monthly = typical * DAYS_PER_MONTH / period if typical is not None else None
            next_due = (dates[-1] + timedelta(days=round(period))).isoformat()
            label = freq[0]
        else:  # manual: average over the last 12 months
            year_ago = (today - timedelta(days=365)).isoformat()
            year_values = [v for d, v in s["days"].items() if d > year_ago and v is not None]
            monthly = sum(year_values) / 12 if year_values else None
            next_due, label, period = None, "manual", None
        last_value = amounts_all[-1] if amounts_all else None
        prev_value = amounts_all[-2] if len(amounts_all) > 1 else None
        item = {
            "name": s["name"], "category": s["category"], "color": s["color"], "frequency": label,
            "typical": round(typical, 2) if typical is not None else None,
            "monthly": round(monthly, 2) if monthly is not None else None,
            "payments": len(dates),
            "last_paid": days[-1], "next_due": next_due, "period_days": round(period) if period else None,
            "last_amount": round(last_value, 2) if last_value is not None else None,
            "prev_amount": round(prev_value, 2) if prev_value is not None else None,
            "source": "manual" if rule == 1 else "auto",
        }
        if typical is None:
            fxmeta.flag_field(item, "typical", s["fx_missing"])
        if monthly is None:
            fxmeta.flag_field(item, "monthly", s["fx_missing"])
        if last_value is None:
            fxmeta.flag_field(item, "last_amount", s["fx_missing"])
        if len(amounts_all) > 1 and prev_value is None:
            fxmeta.flag_field(item, "prev_amount", s["fx_missing"])
        if s["has_missing"]:
            item["incomplete"] = True
            item["fx_unavailable_count"] = s["missing_count"]
            fxmeta.flag_row(item, s["fx_missing"])
        if rule == 0:
            if freq:
                excluded.append(item)
        elif rule == 1 or freq:
            fixed.append(item)
    fixed.sort(key=lambda x: (x["monthly"] is not None, x["monthly"] or 0.0), reverse=True)
    excluded.sort(key=lambda x: (x["monthly"] is not None, x["monthly"] or 0.0), reverse=True)
    monthly_values = [x["monthly"] for x in fixed if x["monthly"] is not None]
    monthly_total = round(sum(monthly_values), 2) if monthly_values else (0.0 if not fixed else None)
    result = {
        "items": fixed, "excluded": excluded, "monthly_total": monthly_total,
        "names": {x["name"].lower() for x in fixed},
        "fx_unavailable": unavailable.summary(),
    }
    if monthly_total is None:
        fxmeta.flag_field(result, "monthly_total", next(
            (x.get("fx_missing") for x in fixed if x.get("fx_missing")), None))
    return result


def fixed_names(conn: Connection, today: date) -> set[str]:
    return detect(conn, today)["names"]
