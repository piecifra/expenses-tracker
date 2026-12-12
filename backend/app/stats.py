"""All chart and KPI numbers. Rows are loaded once per request and aggregated in Python (fast at this size).

basis = "paid"   -> every expense counts on its payment date (matches bank/card statements)
basis = "spread" -> expenses with Days / Covers From are spread over the days they cover (the sheet's "amortized")
ccy   = an enabled currency (default: the configured primary) -> currency of every amount in the answer
        ("value"); "alt" is the other configured currency in dual mode, or the same as "value" in
        single mode.
Each expense keeps the canonical CHF/EUR amounts of its payment date; other display currencies use the
historical CHF rate of that same date through the request's cached rate book.
"""
from __future__ import annotations

import calendar
import json
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from . import currencies
from . import fixed as fixed_costs
from . import fx
from . import fxmeta
from .db import Connection, today
from .fx import display_amount  # re-exported for surface code/tests

R = lambda x: round(x + 0.0, 2)  # noqa: E731  (+0.0 turns -0.0 into 0.0)
CCYS = ("CHF", "EUR")  # legacy import surface; display currencies now come from the catalog


def _add(target, key, value) -> None:
    """Add an available aggregate component, excluding NULL conversions."""
    if value is not None:
        target[key] += value


def _sum(values) -> float:
    """Sum available converted values (empty/all-unavailable sums to 0)."""
    return sum(v for v in values if v is not None)


def _sum_or_none(values) -> float | None:
    """Sum available values, preserving an all-unavailable aggregate as NULL."""
    vals = [v for v in values if v is not None]
    return sum(vals) if vals else None


class FactList(list):
    """Facts plus the original rows excluded because a conversion was unavailable."""

    fx_unavailable: fxmeta.Unavailable | None = None


# ---------------------------------------------------------------- helpers
def month_of(day: str) -> str:
    return day[:7]


def month_bounds(month: str) -> tuple[date, date]:
    y, m = map(int, month.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def add_months(month: str, n: int) -> str:
    y, m = map(int, month.split("-"))
    i = y * 12 + (m - 1) + n
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def months_between(first: str, last: str) -> list[str]:
    out, m = [], first
    while m <= last:
        out.append(m)
        m = add_months(m, 1)
    return out


def cols(ccy: str) -> tuple[str, str]:
    """Legacy canonical column pair (kept for older imports/tests)."""
    return ("amount_eur", "amount_chf") if ccy == "EUR" else ("amount_chf", "amount_eur")


def display_pair(conn, ccy: str | None = None) -> tuple[str, str]:
    """The requested display currency and its "alt" companion.

    ``ccy`` omitted/empty means the configured primary.  In dual mode the alt
    is the other configured currency (secondary when viewing the primary, and
    the primary when viewing the secondary, preserving the historical "other
    currency" API).  In single mode it repeats the display currency so callers
    can keep emitting ``alt`` fields the frontend simply hides.
    """
    config = currencies.get_config(conn)
    display = currencies.normalise(ccy) or config["primary"]
    secondary, primary = config["secondary"], config["primary"]
    if secondary and secondary != display:
        alt = secondary
    elif secondary and display == secondary:
        alt = primary  # viewing the secondary: "alt" stays the other currency
    else:
        alt = display
    return display, alt


def convert_to_ex(conn, amount: float, currency: str, ccy: str,
                  book: fx.RateBook | None = None) -> tuple[float | None, dict | None]:
    """Convert a budget/goal amount and return ``(value, fx_missing)``.

    Identity conversions are always available.  Otherwise the canonical rate
    and, for non-canonical display currencies, the CHF->target rate must both
    exist; a missing rate yields ``(None, fx_missing)`` rather than a 1:1 or
    zero substitution.
    """
    currency, ccy = currencies.normalise(currency), currencies.normalise(ccy)
    if currency == ccy:
        return amount, None
    book = book or fx.rate_book(conn, allow_network=ccy not in ("CHF", "EUR"))
    day = today().isoformat()
    _, chf, eur = book.canonical_amounts(amount, currency, day)
    return fxmeta.display_value(book, amount, currency, day, ccy, chf, eur)


def convert_to(conn, amount: float, currency: str, ccy: str,
              book: fx.RateBook | None = None) -> float | None:
    """Convert a stored budget/statement amount to the display currency.

    Returns None when the required exchange rate is unavailable; callers must
    not treat that as zero or a 1:1 conversion.
    """
    return convert_to_ex(conn, amount, currency, ccy, book)[0]


@dataclass
class Fact:
    day: str
    v: float | None   # amount on this day, display currency (None = FX unavailable)
    alt: float | None # same in the other currency (independently nullable)
    id: int
    name: str
    currency: str
    home_trip: int    # spent during a hometown trip
    trip_id: int | None
    paid_date: str
    amount_v: float | None  # whole expense, display currency
    category_id: int
    category: str
    color: str
    essential: int
    is_travel: int
    is_rent: int
    is_card: int | None       # payment method included in the statement check (None = no payment method)
    payment_method_id: int | None
    pm_name: str | None
    country: str | None
    cashback_pct: float       # cashback of the payment method, in % (0 = none)

    @property
    def travel(self) -> bool:
        """Travel spending: the Travel category (flights, hotels…) plus anything spent on a trip (a restaurant on
        holiday), except on hometown visits, which are normal life."""
        return bool(self.is_travel or (self.trip_id is not None and not self.home_trip))

    @property
    def cashback(self) -> float | None:
        return self.v * self.cashback_pct / 100 if self.v is not None else None


def load_facts(conn: Connection, basis: str, start: str, end: str, ccy: str = "CHF",
               book: fx.RateBook | None = None) -> list[Fact]:
    ccy, alt = display_pair(conn, ccy)
    book = book or fx.rate_book(conn)
    if basis == "spread":
        src = ("SELECT a.expense_id AS id, a.day AS day, a.amount_chf AS alloc_chf, "
               "a.amount_eur AS alloc_eur FROM daily_allocation a")
    else:
        src = ("SELECT x.id AS id, x.date AS day, x.amount_chf AS alloc_chf, "
               "x.amount_eur AS alloc_eur FROM expenses x")
    q = f"""
        SELECT s.day, s.alloc_chf, s.alloc_eur, e.id, e.name, e.currency, e.amount, e.amount_chf, e.amount_eur,
               e.days, e.home_trip, e.trip_id, e.date AS paid_date, c.id AS category_id, c.name AS category, c.color,
               c.essential, c.is_travel, c.is_rent, pm.is_card, e.payment_method_id, pm.name AS pm_name,
               e.country, COALESCE(pm.cashback_pct, 0) AS cashback_pct
        FROM ({src}) s
        JOIN expenses e ON e.id = s.id
        JOIN categories c ON c.id = e.category_id
        LEFT JOIN payment_methods pm ON pm.id = e.payment_method_id
        WHERE s.day BETWEEN ? AND ? AND e.deleted_at IS NULL
        ORDER BY s.day"""
    raw = conn.execute(q, (start, end)).fetchall()
    if raw and (ccy not in ("CHF", "EUR") or alt not in ("CHF", "EUR")):
        # Only non-canonical display targets need a rate: CHF/EUR always use
        # the stored canonical columns.
        wanted = {c for c in (ccy, alt) if c not in ("CHF", "EUR")}
        lo = min(min(start, r["paid_date"]) for r in raw)
        hi = max(max(end, r["paid_date"]) for r in raw)
        book.prefetch(date.fromisoformat(lo), date.fromisoformat(hi), wanted)
    unavailable = fxmeta.Unavailable()
    facts = []
    for r in raw:
        currency = r["currency"]
        whole_v, whole_missing = fxmeta.display_value(
            book, r["amount"], currency, r["paid_date"], ccy,
            r["amount_chf"], r["amount_eur"])
        if alt == ccy:
            whole_alt, alt_missing = whole_v, whole_missing
        else:
            whole_alt, alt_missing = fxmeta.display_value(
                book, r["amount"], currency, r["paid_date"], alt,
                r["amount_chf"], r["amount_eur"])
        if basis == "spread":
            try:
                n_days = max(1, min(int(r["days"] or 1), 3660))
            except (TypeError, ValueError):
                n_days = 1

            def allocated(target: str) -> tuple[float | None, dict | None]:
                if target == currency:
                    # Each allocation row is one covered day, hence amount/n.
                    return r["amount"] / n_days, None
                if target == "CHF":
                    value = r["alloc_chf"]
                elif target == "EUR":
                    value = r["alloc_eur"]
                elif r["alloc_chf"] is None:
                    value = None
                else:
                    rate, _source = book.get_rate(r["paid_date"], "CHF", target)
                    value = None if rate is None else r["alloc_chf"] * rate
                miss = (fxmeta.missing_for(currency, target, r["paid_date"],
                                           r["alloc_chf"], r["alloc_eur"])
                        if value is None else None)
                return value, miss

            v, v_missing = allocated(ccy)
            alt_v, alt_v_missing = (v, v_missing) if alt == ccy else allocated(alt)
        else:
            v, v_missing = whole_v, whole_missing
            alt_v, alt_v_missing = whole_alt, alt_missing
        # Keep a row when either converted field is available; each aggregate
        # below independently excludes the field that is unavailable.  The
        # response-level summary tracks the requested display currency, while
        # an alt-only gap remains visible in the row metadata.
        if v is None:
            unavailable.add_row(r, day="paid_date")
        if v is None and alt_v is None:
            continue
        facts.append(Fact(r["day"], v, alt_v, r["id"], r["name"], currency, r["home_trip"],
                          r["trip_id"], r["paid_date"], whole_v, r["category_id"], r["category"],
                          r["color"], r["essential"], r["is_travel"], r["is_rent"], r["is_card"],
                          r["payment_method_id"], r["pm_name"], r["country"], r["cashback_pct"]))
    # In the charts, anything spent on a trip counts as Travel (a restaurant on holiday is part of what the trip
    # cost). Hometown visits keep their categories. The expense itself keeps its real category (Trips tab, lists).
    tc = conn.execute("SELECT id, name, color, essential FROM categories WHERE is_travel = 1 ORDER BY archived, sort, LOWER(name) LIMIT 1").fetchone()
    if tc:
        for f in facts:
            if f.trip_id is not None and not f.home_trip and not f.is_travel:
                f.category_id, f.category, f.color, f.essential, f.is_travel = tc[0], tc[1], tc[2], tc[3], 1
    return fxmeta.attach(FactList(facts), unavailable)


def income_by_month(conn, start: str, end: str, ccy: str) -> dict[str, float]:
    ccy, _ = display_pair(conn, ccy)
    rows = conn.execute(
        "SELECT id, name, date, amount, currency, amount_chf, amount_eur FROM income WHERE date BETWEEN ? AND ?",
        (start, end),
    ).fetchall()
    out: dict[str, float] = fxmeta.TrackedDict()
    unavailable = fxmeta.Unavailable()
    if not rows:
        return fxmeta.attach(out, unavailable)
    book = fx.rate_book(conn)
    if ccy not in ("CHF", "EUR"):
        book.prefetch(date.fromisoformat(start), date.fromisoformat(end), {ccy})
    for r in rows:
        value, missing = fxmeta.display_value(
            book, r["amount"], r["currency"], r["date"], ccy,
            r["amount_chf"], r["amount_eur"])
        if value is None:
            unavailable.add_row(r, kind="income")
            continue
        month = r["date"][:7]
        out[month] = out.get(month, 0.0) + value
    return fxmeta.attach(out, unavailable)


def data_bounds(conn: Connection) -> tuple[str | None, str | None]:
    r = conn.execute(
        "SELECT MIN(d), MAX(d) FROM ("
        "SELECT MIN(date) d FROM expenses WHERE deleted_at IS NULL "
        "UNION ALL SELECT MAX(date) FROM expenses WHERE deleted_at IS NULL "
        "UNION ALL SELECT MIN(a.day) FROM daily_allocation a JOIN expenses e ON e.id = a.expense_id "
        "WHERE e.deleted_at IS NULL "
        "UNION ALL SELECT MAX(a.day) FROM daily_allocation a JOIN expenses e ON e.id = a.expense_id "
        "WHERE e.deleted_at IS NULL)"
    ).fetchone()
    return r[0], r[1]


def keep(f: Fact, excl_travel: bool, excl_rent: bool) -> bool:
    return not ((excl_travel and f.travel) or (excl_rent and f.is_rent))


def categories(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, name, color, essential, is_travel, is_rent FROM categories ORDER BY sort, LOWER(name)")]


def trip_names(conn) -> dict[int, str]:
    return {r[0]: r[1] for r in conn.execute("SELECT id, name FROM trips")}


def shop_key(f: "Fact") -> tuple:
    """Shops for the "top" lists: a trip counts as one entry (its total), not as each of its expenses."""
    return ("trip", f.trip_id) if f.trip_id else ("shop", f.name)


def shop_entries(totals: dict[tuple, float], names: dict[int, str], n: int) -> list[dict]:
    out = []
    for (kind, k), v in sorted(totals.items(), key=lambda kv: -kv[1])[:n]:
        out.append({"name": names.get(k, "?"), "value": R(v), "trip_id": k} if kind == "trip" else {"name": k, "value": R(v)})
    return out


def complete_months(months: list[str], first_day: str | None) -> list[str]:
    """Months that are over (before the current month) and fully covered by the data."""
    cur = today().isoformat()[:7]
    out = []
    for m in months:
        if m >= cur or (first_day and m < first_day[:7]):
            continue
        if first_day and m == first_day[:7] and first_day[8:] > "03":  # data starts mid-month
            continue
        out.append(m)
    return out


def total_budget_ex(conn, ccy: str) -> tuple[float | None, dict | None, dict | None]:
    """Return ``(converted_limit, fx_missing, raw_budget)`` for the overall budget."""
    r = conn.execute("SELECT value FROM settings WHERE key = 'budget_total'").fetchone()
    if not r or not r[0]:
        return None, None, None
    b = json.loads(r[0])
    value, missing = convert_to_ex(conn, b["amount"], b["currency"], ccy)
    return (R(value) if value is not None else None), missing, b


def total_budget(conn, ccy: str) -> float | None:
    return total_budget_ex(conn, ccy)[0]


# ---------------------------------------------------------------- overview (dashboard)
def overview(conn, basis: str, start_month: str | None, end_month: str | None,
             excl_travel: bool = False, excl_rent: bool = False, ccy: str = "CHF") -> dict:
    first, last = data_bounds(conn)
    if not first:
        return {"months": [], "empty": True, "ccy": ccy,
                "paid_in_primary": [], "paid_in_secondary": [],
                "paid_in_chf": [], "paid_in_eur": [],
                "fx_unavailable": {"count": 0, "rows": []}}
    cur_month = today().isoformat()[:7]
    # start/end are months (YYYY-MM) or days (YYYY-MM-DD, e.g. the last 30 days).
    start_arg, end_arg = start_month or first[:7], end_month or cur_month
    if end_arg < start_arg:
        start_arg, end_arg = end_arg, start_arg
    by_days = len(start_arg) == 10 or len(end_arg) == 10
    start_month, end_month = start_arg[:7], end_arg[:7]
    months = months_between(start_month, end_month)
    start = start_arg if len(start_arg) == 10 else month_bounds(start_month)[0].isoformat()
    end = end_arg if len(end_arg) == 10 else month_bounds(end_month)[1].isoformat()
    idx = {m: i for i, m in enumerate(months)}
    n = len(months)
    zeros = lambda: [0.0] * n  # noqa: E731

    all_facts = load_facts(conn, basis, start, end, ccy)
    tnames = trip_names(conn)
    facts = [f for f in all_facts if keep(f, excl_travel, excl_rent)]
    paid = load_facts(conn, "paid", start, end, ccy) if basis != "paid" else all_facts
    paid_f = [f for f in paid if keep(f, excl_travel, excl_rent)]
    cats = categories(conn)
    fixed_set = fixed_costs.fixed_names(conn, today())
    unavailable = fxmeta.Unavailable()
    unavailable.merge(all_facts)
    if paid is not all_facts:
        unavailable.merge(paid)

    total, total_alt = zeros(), zeros()
    by_cat: dict[str, list[float]] = defaultdict(zeros)
    essential, non_essential = zeros(), zeros()
    weekend, weekday = zeros(), zeros()
    first_half, second_half = zeros(), zeros()
    hometown, elsewhere = zeros(), zeros()
    in_chf, in_eur = zeros(), zeros()
    currency_config = currencies.get_config(conn)
    primary, secondary = currency_config["primary"], currency_config["secondary"]
    in_primary, in_secondary = zeros(), zeros()
    fixed_s, variable_s = zeros(), zeros()
    by_country: dict[str, list[float]] = defaultdict(zeros)
    groc_country: dict[str, list[float]] = defaultdict(zeros)
    flow_fixed: dict[str, float] = defaultdict(float)
    flow_var: dict[str, float] = defaultdict(float)
    by_day: dict[str, float] = defaultdict(float)
    shops: dict[tuple, float] = defaultdict(float)  # shop_key -> amount
    tree: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))

    for f in facts:
        i = idx[month_of(f.day)]
        d = date.fromisoformat(f.day)
        _add(total, i, f.v)
        _add(total_alt, i, f.alt)
        _add(by_cat[f.category], i, f.v)
        _add(essential if f.essential else non_essential, i, f.v)
        _add(weekend if d.weekday() >= 5 else weekday, i, f.v)
        _add(first_half if d.day <= 15 else second_half, i, f.v)
        _add(hometown if f.home_trip else elsewhere, i, f.v)
        _add(in_eur if f.currency == "EUR" else in_chf, i, f.v)
        if f.currency == primary:
            _add(in_primary, i, f.v)
        elif secondary and f.currency == secondary:
            _add(in_secondary, i, f.v)
        is_fixed = f.name.lower() in fixed_set
        _add(fixed_s if is_fixed else variable_s, i, f.v)
        _add(flow_fixed if is_fixed else flow_var, f.category, f.v)
        ctry = f.country or "Unknown"
        _add(by_country[ctry], i, f.v)
        if f.category.lower() == "groceries":
            _add(groc_country[ctry], i, f.v)
        _add(by_day, f.day, f.v)
        leaf = f"✈ {tnames.get(f.trip_id, '?')}" if f.trip_id and not f.home_trip else f.name
        _add(tree[f.category], leaf, f.v)
        if not f.is_rent:
            _add(shops, shop_key(f), f.v)

    # Full vs excl. Travel vs excl. Rent vs excl. both (always from the unfiltered rows).
    variants = {"full": zeros(), "excl_travel": zeros(), "excl_rent": zeros(), "everyday": zeros()}
    ess_all, non_ess_all = zeros(), zeros()
    for f in all_facts:
        i = idx[month_of(f.day)]
        _add(variants["full"], i, f.v)
        _add(ess_all if f.essential else non_ess_all, i, f.v)
        if not f.travel:
            _add(variants["excl_travel"], i, f.v)
        if not f.is_rent:
            _add(variants["excl_rent"], i, f.v)
        if not f.travel and not f.is_rent:
            _add(variants["everyday"], i, f.v)

    rolling3 = [R(sum(total[max(0, i - 2): i + 1]) / len(total[max(0, i - 2): i + 1])) for i in range(n)]

    # Transactions (always by payment date).
    tx_count, tx_sum = [0] * n, zeros()
    for f in paid_f:
        i = idx[month_of(f.day)]
        if f.v is not None:
            tx_count[i] += 1
            tx_sum[i] += f.v
    avg_ticket = [R(tx_sum[i] / tx_count[i]) if tx_count[i] else 0 for i in range(n)]

    # Income and savings.
    inc = income_by_month(conn, start, end, ccy)
    unavailable.merge(inc)
    income = [R(inc.get(m, 0.0)) for m in months]
    savings = [R(income[i] - total[i]) if income[i] else None for i in range(n)]
    savings_rate = [R(100 * (income[i] - total[i]) / income[i]) if income[i] else None for i in range(n)]

    # Day-of-week profile: average spend per calendar day of each weekday.
    last_day = min(date.fromisoformat(end), today())
    dow_days = [0] * 7
    d = date.fromisoformat(start)
    while d <= last_day:
        dow_days[d.weekday()] += 1
        d += timedelta(days=1)
    dow_sum = [0.0] * 7
    for day, v in by_day.items():
        dow_sum[date.fromisoformat(day).weekday()] += v
    dow = [R(dow_sum[i] / dow_days[i]) if dow_days[i] else 0 for i in range(7)]

    # Year over year.
    years = sorted({m[:4] for m in months})
    yoy_raw = {y: [0.0] * 12 for y in years}
    for m, v in zip(months, total):
        yoy_raw[m[:4]][int(m[5:]) - 1] += v
    yoy_cum = {}
    for y, vals in yoy_raw.items():
        acc, out = 0.0, []
        for k, v in enumerate(vals):
            acc += v
            m = f"{y}-{k + 1:02d}"
            out.append(R(acc) if first[:7] <= m <= end_month else None)  # nothing before your first expense
        yoy_cum[y] = out
    yoy = {y: [R(v) if start_month <= f"{y}-{k + 1:02d}" <= end_month else None for k, v in enumerate(vals)]
           for y, vals in yoy_raw.items()}

    # Seasonality & category stats over complete months only.
    # Complete months: over, covered by the data and entirely inside the period.
    complete = [m for m in complete_months(months, first)
                if month_bounds(m)[0].isoformat() >= start and month_bounds(m)[1].isoformat() <= end]
    ci = [idx[m] for m in complete]
    season_sum, season_n = [0.0] * 12, [0] * 12
    for i in ci:
        k = int(months[i][5:]) - 1
        season_sum[k] += total[i]
        season_n[k] += 1
    seasonality = [R(season_sum[k] / season_n[k]) if season_n[k] else None for k in range(12)]

    cat_stats = []
    for c in cats:
        if c["name"] not in by_cat:
            continue
        series = by_cat[c["name"]]
        vals = [series[i] for i in ci]
        avg = sum(vals) / len(vals) if vals else 0.0
        std = math.sqrt(sum((v - avg) ** 2 for v in vals) / len(vals)) if vals else 0.0
        cat_stats.append({"name": c["name"], "color": c["color"], "essential": c["essential"], "total": R(sum(series)),
                          "avg": R(avg), "std": R(std), "min": R(min(vals)) if vals else 0, "max": R(max(vals)) if vals else 0})
    cat_stats.sort(key=lambda x: -x["total"])

    # Top shops and Pareto (Rent-type categories excluded).
    top_shops = shop_entries(shops, tnames, 15)
    non_rent_paid = [f for f in paid_f if not f.is_rent]
    non_rent_total = _sum(f.v for f in non_rent_paid)
    # Biggest payments: a trip counts as one (all its expenses together).
    big_items: list[dict] = []
    trip_tot: dict[int, dict] = {}
    for f in non_rent_paid:
        if f.v is None:
            continue
        if f.trip_id:
            t = trip_tot.setdefault(f.trip_id, {"id": None, "trip_id": f.trip_id, "name": tnames.get(f.trip_id, "?"),
                                                "date": f.day, "category": "Trip", "v": 0.0})
            t["v"] += f.v
            t["date"] = min(t["date"], f.day)
        else:
            big_items.append({"id": f.id, "name": f.name, "date": f.day, "category": f.category, "v": f.v})
    big_items += trip_tot.values()
    biggest = sorted(big_items, key=lambda x: -x["v"])[:20]
    acc, pareto = 0.0, []
    for x in biggest:
        acc += x["v"]
        pareto.append({"id": x["id"], "trip_id": x.get("trip_id"), "name": x["name"], "date": x["date"], "category": x["category"],
                       "value": R(x["v"]), "cum_pct": R(100 * acc / non_rent_total) if non_rent_total else 0})

    # Histogram of payment sizes (bucket edges in the display currency).
    edges = [0, 10, 25, 50, 100, 250, 500, 1000, float("inf")]
    labels = ["<10", "10–25", "25–50", "50–100", "100–250", "250–500", "500–1000", "1000+"]
    hist = [0] * len(labels)
    for f in paid_f:
        if f.v is None:
            continue
        for k in range(len(labels)):
            if edges[k] <= f.v < edges[k + 1]:
                hist[k] += 1
                break

    # Records.
    records: dict = {}
    if by_day:
        dmax = max(by_day.items(), key=lambda kv: kv[1])
        records["most_expensive_day"] = {"date": dmax[0], "value": R(dmax[1])}
        weeks: dict[str, float] = defaultdict(float)
        for day, v in by_day.items():
            dd = date.fromisoformat(day)
            weeks[(dd - timedelta(days=dd.weekday())).isoformat()] += v
        wmax = max(weeks.items(), key=lambda kv: kv[1])
        records["most_expensive_week"] = {"week_of": wmax[0], "value": R(wmax[1])}
    if ci:
        cmin = min(ci, key=lambda i: total[i])
        records["cheapest_month"] = {"month": months[cmin], "value": R(total[cmin])}
        cmax = max(ci, key=lambda i: total[i])
        records["priciest_month"] = {"month": months[cmax], "value": R(total[cmax])}
    spend_days = {f.day for f in paid}
    d, streak, best, best_end, no_spend = date.fromisoformat(max(start, first)), 0, 0, None, 0
    while d <= last_day:
        if d.isoformat() in spend_days:
            streak = 0
        else:
            no_spend += 1
            streak += 1
            if streak > best:
                best, best_end = streak, d
        d += timedelta(days=1)
    records["no_spend_days"] = no_spend
    if best_end:
        records["longest_no_spend_streak"] = {"days": best, "from": (best_end - timedelta(days=best - 1)).isoformat(),
                                              "to": best_end.isoformat()}

    # Cards per month (by payment date, like "Spese Carte").
    # Per payment method and month (by payment date, like "Spese Carte").
    card_series: dict[str, list[float]] = {}  # every payment method (cards, bank accounts, cash…)
    no_method = zeros()
    cashback = zeros()  # by payment date, whatever the basis: it is earned when you pay
    for f in paid:
        i = idx[month_of(f.day)]
        _add(cashback, i, f.cashback)
        if f.payment_method_id is None:
            _add(no_method, i, f.v)
        else:
            _add(card_series.setdefault(f.pm_name, zeros()), i, f.v)

    # Shops you pay at in most months (the sheet's "recurring monthly costs": seen in 8+ months).
    complete_set = set(complete)
    shop_months: dict[str, set] = defaultdict(set)
    shop_tot: dict[str, float] = defaultdict(float)
    for f in paid_f:
        m = month_of(f.day)
        if m in complete_set and f.v is not None:
            shop_months[f.name].add(m)
            shop_tot[f.name] += f.v
    need = max(3, min(8, math.ceil(0.6 * len(complete)))) if complete else None
    regular = sorted(
        ({"name": k, "months": len(v), "avg_month": R(shop_tot[k] / len(complete)), "total": R(shop_tot[k])}
         for k, v in shop_months.items() if need and len(v) >= need),
        key=lambda x: -x["avg_month"],
    )[:15]

    # Average per month: over the complete months; for short periods (this month, the last 30/90 days)
    # the pace of the days covered instead, scaled to a 30.44-day month.
    span_from = max(date.fromisoformat(start), date.fromisoformat(first))
    span_to = min(date.fromisoformat(end), today())
    span_days = max(0, (span_to - span_from).days + 1)
    use_pace = by_days or not ci

    def avg_over_complete(series):
        if use_pace:
            return R(sum(series) / span_days * fixed_costs.DAYS_PER_MONTH) if span_days else None
        return R(sum(series[i] for i in ci) / len(ci)) if ci else None

    # The sheet's key figures. Always over every expense of the period (the excl. Travel / Rent switches don't apply).
    full = variants["full"]
    summary = {
        "total": R(sum(full)), "essential": R(sum(ess_all)), "non_essential": R(sum(non_ess_all)),
        "without_travel": R(sum(variants["excl_travel"])),
        "avg": avg_over_complete(full), "avg_essential": avg_over_complete(ess_all),
        "avg_non_essential": avg_over_complete(non_ess_all), "avg_without_travel": avg_over_complete(variants["excl_travel"]),
        "months": len(ci), "avg_basis": "pace" if use_pace else "months", "days": span_days,
        "cashback": R(sum(cashback)), "avg_cashback": avg_over_complete(cashback),
    }

    # Groceries basket per country (by payment date): visits and average ticket.
    basket: dict[str, list] = defaultdict(lambda: [0.0, 0])
    for f in paid_f:
        if f.category.lower() == "groceries" and f.v is not None:
            b = basket[f.country or "Unknown"]
            b[0] += f.v
            b[1] += 1
    baskets = sorted(({"country": k, "total": R(v[0]), "visits": v[1], "avg": R(v[0] / v[1]) if v[1] else 0}
                      for k, v in basket.items()), key=lambda x: -x["total"])

    rr = lambda xs: [R(x) for x in xs]  # noqa: E731
    cat_order = [c["name"] for c in cats if c["name"] in by_cat]
    country_order = sorted(by_country, key=lambda k: (k == "Unknown", -sum(by_country[k])))
    budget_total, budget_missing, budget_raw = total_budget_ex(conn, ccy)
    if budget_missing and budget_raw is not None:
        unavailable.add("budget", "total", "Total budget", budget_raw.get("amount"),
                        budget_raw.get("currency"), today().isoformat())
    result = {
        "summary": summary, "regular_shops": regular, "regular_min_months": need,
        "daily": [[d, R(v)] for d, v in sorted(by_day.items())],
        "by_country": {k: rr(by_country[k]) for k in country_order},
        "groceries_by_country": {k: rr(groc_country[k]) for k in sorted(groc_country, key=lambda k: -sum(groc_country[k]))},
        "groceries_baskets": baskets,
        "flow": {"income": R(sum(income)), "fixed": {k: R(v) for k, v in flow_fixed.items() if v},
                 "variable": {k: R(v) for k, v in flow_var.items() if v}},
        "basis": basis, "ccy": ccy, "months": months, "complete_months": complete, "start": start, "end": end,
        "excl_travel": excl_travel, "excl_rent": excl_rent,
        "categories": [{"name": c["name"], "color": c["color"], "essential": c["essential"]} for c in cats],
        "total": rr(total), "total_alt": rr(total_alt), "rolling3": rolling3,
        "budget_total": budget_total,
        **({"budget_total_unavailable": True, "budget_total_fx_missing": budget_missing}
           if budget_missing else {}),
        "fx_unavailable": unavailable.summary(),
        "by_category": {k: rr(by_cat[k]) for k in cat_order},
        "essential": rr(essential), "non_essential": rr(non_essential),
        "fixed": rr(fixed_s), "variable": rr(variable_s),
        "variants": {k: rr(v) for k, v in variants.items()},
        "weekend": rr(weekend), "weekday": rr(weekday),
        "first_half": rr(first_half), "second_half": rr(second_half),
        "hometown": rr(hometown), "elsewhere": rr(elsewhere),
        "paid_in_chf": rr(in_chf), "paid_in_eur": rr(in_eur),
        "paid_in_primary": rr(in_primary), "paid_in_secondary": rr(in_secondary),
        "income": income, "savings": savings, "savings_rate": savings_rate, "has_income": any(income),
        "tx_count": tx_count, "avg_ticket": avg_ticket,
        "dow": dow, "yoy": yoy, "yoy_cumulative": yoy_cum, "seasonality": seasonality,
        "category_stats": cat_stats, "top_shops": top_shops, "pareto": pareto,
        "pareto_share": pareto[-1]["cum_pct"] if pareto else 0,
        "histogram": {"labels": labels, "counts": hist},
        "treemap": [{"name": c, "children": [{"name": s, "value": R(v)} for s, v in sorted(tree[c].items(), key=lambda kv: -kv[1])]}
                    for c in cat_order],
        "records": records,
        "cards": {"names": list(card_series), "series": {k: rr(v) for k, v in card_series.items()},
                  "no_method": rr(no_method)},
        "cashback": rr(cashback),
        "grand_total": R(sum(total)),
        "avg_month": R(sum(total[i] for i in ci) / len(ci)) if ci else None,
    }
    return result


# ---------------------------------------------------------------- two-period comparison (Q2)
def _expand_period_bound(value: str, *, start: bool) -> str:
    """YYYY-MM -> first/last day of the month; YYYY-MM-DD -> itself (validated)."""
    if len(value) == 7:
        return month_bounds(value)[0 if start else 1].isoformat()
    if len(value) != 10:
        raise ValueError(f"invalid period bound {value!r} (YYYY-MM or YYYY-MM-DD)")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"invalid period bound {value!r} (YYYY-MM or YYYY-MM-DD)")
    return parsed.isoformat()


def _period_meta(start: str, end: str) -> dict:
    """Inclusive ISO bounds and their day count (never zero: the route rejects reversed ranges)."""
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    return {"start": start, "end": end, "days": days}


def _category_meta(conn, facts_by_period: dict[str, list[Fact]]) -> dict[int, dict]:
    """Category metadata from the canonical table, with a fallback to the loaded facts."""
    out = {c["id"]: c for c in categories(conn)}
    for facts in facts_by_period.values():
        for f in facts:
            out.setdefault(f.category_id, {
                "id": f.category_id, "name": f.category, "color": f.color,
                "essential": f.essential, "is_travel": f.is_travel, "is_rent": f.is_rent,
            })
    return out


def compare(conn, basis: str, a_start: str, a_end: str, b_start: str, b_end: str,
            excl_travel: bool = False, excl_rent: bool = False, ccy: str = "CHF") -> dict:
    """Compare two inclusive periods through the canonical stats layer.

    Both periods use ``load_facts`` + ``keep`` exactly like ``overview`` so category values, trip
    attribution, currencies and exclusions stay in parity with the existing stats.  The waterfall is
    built in integer cents: A total + category deltas + the explicit rounding residual = B total.
    """
    a_start, a_end = _expand_period_bound(a_start, start=True), _expand_period_bound(a_end, start=False)
    b_start, b_end = _expand_period_bound(b_start, start=True), _expand_period_bound(b_end, start=False)
    if a_start > a_end:
        raise ValueError("a_start must be on or before a_end")
    if b_start > b_end:
        raise ValueError("b_start must be on or before b_end")
    periods = {"a": _period_meta(a_start, a_end), "b": _period_meta(b_start, b_end)}
    loaded = {
        "a": load_facts(conn, basis, a_start, a_end, ccy),
        "b": load_facts(conn, basis, b_start, b_end, ccy),
    }
    unavailable = fxmeta.Unavailable()
    unavailable.merge(loaded["a"])
    unavailable.merge(loaded["b"])
    facts = {k: [f for f in loaded[k] if keep(f, excl_travel, excl_rent)] for k in ("a", "b")}
    raw_total = {k: _sum(f.v for f in facts[k]) for k in ("a", "b")}
    total = {k: R(raw_total[k]) for k in ("a", "b")}
    total_c = {k: round(total[k] * 100) for k in ("a", "b")}
    payments = {k: len({f.id for f in facts[k] if f.v is not None}) for k in ("a", "b")}

    kpis: dict[str, dict] = {}
    for k in ("a", "b"):
        days = periods[k]["days"]
        kpis[k] = {
            "total": total[k],
            "per_day": R(raw_total[k] / days) if days else 0,
            "payments": payments[k],
            "avg_ticket": R(raw_total[k] / payments[k]) if payments[k] else 0,
        }

    # Per-category raw sums, then cent-rounded display values.  A category present in only one
    # period is still a row: its other side is 0, which keeps one-sided deltas in the waterfall.
    by_cat: dict[str, dict[int, float]] = {"a": defaultdict(float), "b": defaultdict(float)}
    for k in ("a", "b"):
        for f in facts[k]:
            _add(by_cat[k], f.category_id, f.v)
    meta = _category_meta(conn, facts)
    cat_ids = set(by_cat["a"]) | set(by_cat["b"])
    rows: list[dict] = []
    for cid in cat_ids:
        m = meta[cid]
        a_raw, b_raw = by_cat["a"].get(cid, 0.0), by_cat["b"].get(cid, 0.0)
        a_c, b_c = round(R(a_raw) * 100), round(R(b_raw) * 100)
        rows.append({
            "id": cid,
            "category_id": cid,
            "name": m["name"],
            "color": m["color"],
            "essential": m["essential"],
            "is_travel": m["is_travel"],
            "is_rent": m["is_rent"],
            "a": a_c / 100,
            "b": b_c / 100,
            "delta": (b_c - a_c) / 100,
            "delta_pct": R(100 * (b_raw - a_raw) / a_raw) if a_raw else None,
            "a_per_day": R(a_raw / periods["a"]["days"]) if periods["a"]["days"] else 0,
            "b_per_day": R(b_raw / periods["b"]["days"]) if periods["b"]["days"] else 0,
            "_a_c": a_c,
            "_b_c": b_c,
        })
    rows.sort(key=lambda r: (-(r["_a_c"] + r["_b_c"]), r["name"].lower()))

    # Integer-cent waterfall: exact by construction; the residual is explicit, never hidden.
    delta_c = total_c["b"] - total_c["a"]
    residual_c = delta_c - sum(r["_b_c"] - r["_a_c"] for r in rows)
    steps = [{
        "category_id": r["category_id"], "name": r["name"], "color": r["color"],
        "a": r["a"], "b": r["b"], "delta": r["delta"],
        "direction": "up" if r["delta"] > 0 else ("down" if r["delta"] < 0 else "flat"),
    } for r in rows]
    waterfall = {
        "a_total": total["a"],
        "b_total": total["b"],
        "delta": delta_c / 100,
        "steps": steps,
        "rounding": residual_c / 100,
        "reconciled": True,
    }

    # Make the rounding between rounded category values and the canonical total visible per period.
    for k in ("a", "b"):
        cat_c = sum(r[f"_{k}_c"] for r in rows)
        kpis[k]["category_total"] = cat_c / 100
        kpis[k]["category_rounding"] = (total_c[k] - cat_c) / 100
    raw_avg_ticket = {
        k: raw_total[k] / payments[k] if payments[k] else 0 for k in ("a", "b")
    }
    kpis["delta"] = {
        "total": delta_c / 100,
        "total_pct": R(100 * (raw_total["b"] - raw_total["a"]) / raw_total["a"]) if raw_total["a"] else None,
        "per_day": R(raw_total["b"] / periods["b"]["days"] - raw_total["a"] / periods["a"]["days"])
        if periods["a"]["days"] and periods["b"]["days"] else 0,
        "payments": payments["b"] - payments["a"],
        "avg_ticket": R(raw_avg_ticket["b"] - raw_avg_ticket["a"]),
    }

    drill_params = {"basis": basis, "excl_travel": bool(excl_travel), "excl_rent": bool(excl_rent)}
    for r in rows:
        r["drilldown"] = {
            k: {"category_id": r["category_id"], "start": periods[k]["start"],
                "end": periods[k]["end"], **drill_params}
            for k in ("a", "b")
        }
        del r["_a_c"], r["_b_c"]

    return {
        "basis": basis,
        "ccy": ccy,
        "excl_travel": bool(excl_travel),
        "excl_rent": bool(excl_rent),
        "periods": periods,
        "kpis": kpis,
        "categories": rows,
        "waterfall": waterfall,
        "fx_unavailable": unavailable.summary(),
        "drilldown": {
            "endpoint": "/api/expenses",
            "category_param": "category_id",
            "params": drill_params,
            "periods": {k: {"start": periods[k]["start"], "end": periods[k]["end"]} for k in ("a", "b")},
            "amount_field": "period_amount_display",
        },
        "caveats": [
            ("Payments are distinct expenses contributing to the period after the active "
             "Travel/Rent exclusions."),
            ("Average ticket = period total / payments. On the spread basis it is an allocated "
             "amount, not the original payment."),
            "Trip spending counts as Travel except hometown trips, matching the canonical stats layer.",
            ("Spread drill-downs filter by allocation day and expose period_amount_display "
             "(plus legacy period_amount_chf/period_amount_eur); the expense list's full payment "
             "amounts (sum_display / sum_chf / sum_eur) can differ from the comparison total."),
            ("Category values are rounded to cents; waterfall.rounding is the explicit residual "
             "that makes A total + category deltas = B total exactly."),
        ],
    }


# ---------------------------------------------------------------- one month (home screen)
def month_summary(conn, month: str, basis: str, ccy: str = "CHF") -> dict:
    ms, me = month_bounds(month)
    prev = add_months(month, -1)
    ly = add_months(month, -12)
    t = today()
    is_current = month == t.isoformat()[:7]
    days_in = calendar.monthrange(ms.year, ms.month)[1]

    facts = load_facts(conn, basis, ms.isoformat(), me.isoformat(), ccy)
    prev_facts = load_facts(conn, basis, *(x.isoformat() for x in month_bounds(prev)), ccy)
    ly_facts = load_facts(conn, basis, *(x.isoformat() for x in month_bounds(ly)), ccy)
    ly_total = _sum(f.v for f in ly_facts)
    paid = load_facts(conn, "paid", ms.isoformat(), me.isoformat(), ccy) if basis != "paid" else facts
    unavailable = fxmeta.Unavailable()
    for source in (facts, prev_facts, ly_facts, paid):
        unavailable.merge(source)

    total = _sum(f.v for f in facts)
    total_alt = _sum(f.alt for f in facts)
    prev_total = _sum(f.v for f in prev_facts)
    # In the current month, compare with the same days of last month (1st to today's day).
    prev_to_date = None
    if is_current:
        pm_start, pm_end = month_bounds(prev)
        cut = min(t.day, pm_end.day)
        prev_to_date = _sum(f.v for f in prev_facts if int(f.day[8:10]) <= cut)
    ess = _sum(f.v for f in facts if f.essential)
    everyday = _sum(f.v for f in facts if not f.travel and not f.is_rent)

    cats = {c["name"]: c for c in categories(conn)}
    by_cat: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    everyday_cat: dict[str, bool] = {}
    for f in facts:
        _add(by_cat[f.category], 0, f.v)
        _add(by_cat[f.category], 1, f.alt)
        everyday_cat[f.category] = not (f.is_travel or f.is_rent)
    for f in prev_facts:
        _add(by_cat[f.category], 2, f.v)
    by_category = sorted(
        ({"name": k, "color": cats[k]["color"], "essential": cats[k]["essential"], "value": R(v[0]), "alt": R(v[1]),
          "prev": R(v[2]), "pct": R(100 * v[0] / total) if total else 0} for k, v in by_cat.items()),
        key=lambda x: -x["value"],
    )

    def cumulative(fs, first: date, last: date, upto: date | None = None):
        per = defaultdict(float)
        for f in fs:
            _add(per, f.day, f.v)
        out, acc, d = [], 0.0, first
        while d <= last:
            acc += per[d.isoformat()]
            out.append(R(acc) if upto is None or d <= upto else None)
            d += timedelta(days=1)
        return out

    pms, pme = month_bounds(prev)
    shops: dict[tuple, float] = defaultdict(float)  # shop_key -> amount
    for f in facts:
        if not f.is_rent:
            _add(shops, shop_key(f), f.v)

    # Average of the last 6 months before this one.
    six = [add_months(month, -k) for k in range(1, 7)]
    first, _ = data_bounds(conn)
    six = [m for m in six if first and m >= first[:7]]
    six_avg = None
    if six:
        lo, hi = month_bounds(six[-1])[0], month_bounds(six[0])[1]
        six_facts = load_facts(conn, basis, lo.isoformat(), hi.isoformat(), ccy)
        unavailable.merge(six_facts)
        six_avg = R(_sum(f.v for f in six_facts) / len(six))

    def project(spent: float, everyday_part: float) -> float:
        """Month-end estimate: everyday spend extrapolated, rent and trips counted once."""
        if not is_current:
            return spent
        return (spent - everyday_part) + everyday_part / t.day * days_in

    # Fixed costs expected later this month and not paid yet (e.g. rent on the 29th).
    due_rest = 0.0
    due_items = []
    if is_current:
        due_fixed = fixed_costs.detect(conn, t, ccy)
        unavailable.merge(due_fixed)
        for item in due_fixed["items"]:
            nd = item["next_due"]
            if nd and ms.isoformat() <= nd <= me.isoformat() and item["last_paid"] < ms.isoformat():
                if item.get("typical") is None:
                    continue
                due_rest += item["typical"]
                due_items.append(item["name"])
    projection = R(project(total, everyday) + due_rest) if is_current else None

    # Budgets.
    budget_rows = conn.execute(
        "SELECT b.category_id, b.amount, b.currency, c.name, c.color, c.is_travel, c.is_rent "
        "FROM budgets b JOIN categories c ON c.id = b.category_id ORDER BY c.sort, LOWER(c.name)").fetchall()
    budgets = []
    for b in budget_rows:
        limit, limit_missing = convert_to_ex(conn, b["amount"], b["currency"], ccy)
        spent = by_cat[b["name"]][0] if b["name"] in by_cat else 0.0
        proj = project(spent, 0.0 if (b["is_travel"] or b["is_rent"]) else spent)
        if limit is None:
            unavailable.add("budget", b["category_id"], b["name"], b["amount"],
                            b["currency"], today().isoformat())
            budgets.append({
                "category_id": b["category_id"], "name": b["name"], "color": b["color"],
                "budget": None, "budget_unavailable": True, "budget_fx_missing": limit_missing,
                "spent": R(spent), "projection": R(proj),
                "left": None, "left_unavailable": True, "left_fx_missing": limit_missing,
                "pct": None, "status": "unavailable", "fx_missing": limit_missing,
            })
            continue
        status = "over" if spent > limit else ("risk" if proj > limit * 1.02 else "ok")
        budgets.append({"category_id": b["category_id"], "name": b["name"], "color": b["color"], "budget": R(limit),
                        "spent": R(spent), "projection": R(proj), "left": R(limit - spent),
                        "pct": R(100 * spent / limit) if limit else None, "status": status})
    overall, overall_missing, overall_raw = total_budget_ex(conn, ccy)
    budget_total = None
    if overall_raw is not None:
        proj = projection if projection is not None else total
        if overall is None:
            unavailable.add("budget", "total", "Total budget", overall_raw.get("amount"),
                            overall_raw.get("currency"), today().isoformat())
            budget_total = {
                "budget": None, "budget_unavailable": True, "budget_fx_missing": overall_missing,
                "spent": R(total), "left": None, "left_unavailable": True,
                "left_fx_missing": overall_missing, "projection": R(proj), "pct": None,
                "status": "unavailable", "fx_missing": overall_missing,
            }
        else:
            budget_total = {"budget": overall, "spent": R(total), "left": R(overall - total), "projection": R(proj),
                            "pct": R(100 * total / overall) if overall else None,
                            "status": "over" if total > overall else ("risk" if proj > overall * 1.02 else "ok")}

    # Per payment method.
    by_card: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for f in paid:
        b = by_card[f.pm_name or "No payment method"]
        _add(b, 0, f.v)
        _add(b, 1, f.cashback)
    cashback = _sum(f.cashback for f in paid)

    trips = defaultdict(float)
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM trips")}
    for f in facts:
        if f.trip_id:
            _add(trips, names.get(f.trip_id, "?"), f.v)

    # Income and savings.
    income_data = income_by_month(conn, ms.isoformat(), me.isoformat(), ccy)
    unavailable.merge(income_data)
    income = income_data.get(month, 0.0)

    # Fixed costs due soon (current month only).
    upcoming = []
    if is_current:
        horizon = (t + timedelta(days=31)).isoformat()
        upcoming_fixed = fixed_costs.detect(conn, t, ccy)
        unavailable.merge(upcoming_fixed)
        for item in upcoming_fixed["items"]:
            if item["next_due"] and item["next_due"] <= horizon:
                upcoming.append(item)
        upcoming.sort(key=lambda x: x["next_due"])

    def four(fs):
        return {"total": R(_sum(f.v for f in fs)), "essential": R(_sum(f.v for f in fs if f.essential)),
                "non_essential": R(_sum(f.v for f in fs if not f.essential)),
                "without_travel": R(_sum(f.v for f in fs if not f.travel))}

    prev_same = prev_facts
    if is_current:
        cut = min(t.day, month_bounds(prev)[1].day)
        prev_same = [f for f in prev_facts if int(f.day[8:10]) <= cut]
    summary = {"this": four(facts), "prev": four(prev_same), "prev_full": four(prev_facts)}

    return {
        "month": month, "basis": basis, "ccy": ccy, "is_current": is_current, "summary": summary,
        "total": R(total), "total_alt": R(total_alt),
        "essential": R(ess), "non_essential": R(total - ess), "everyday": R(everyday),
        "prev_month": prev, "prev_total": R(prev_total),
        "prev_to_date": R(prev_to_date) if prev_to_date is not None else None,
        "compare_day": min(t.day, month_bounds(prev)[1].day) if is_current else None,
        "delta_pct": (R(100 * (total - prev_to_date) / prev_to_date) if prev_to_date else None) if is_current
        else (R(100 * (total - prev_total) / prev_total) if prev_total else None),
        "fixed_still_due": R(due_rest) if is_current else None, "fixed_still_due_names": due_items,
        "last_year_total": R(ly_total) if ly_total else None,
        "six_month_avg": six_avg, "projection": projection,
        "tx_count": sum(1 for f in paid if f.v is not None),
        "avg_ticket": R(_sum(f.v for f in paid) / sum(1 for f in paid if f.v is not None))
        if any(f.v is not None for f in paid) else 0,
        "by_category": by_category,
        "cumulative": cumulative(facts, ms, me, t if is_current else None),
        "cumulative_prev": cumulative(prev_facts, pms, pme),
        "top_shops": shop_entries(shops, trip_names(conn), 8),
        "by_card": [{"name": k, "value": R(v[0]), "cashback": R(v[1])} for k, v in sorted(by_card.items(), key=lambda kv: -kv[1][0])],
        "cashback": R(cashback),
        "trips": [{"name": k, "value": R(v)} for k, v in sorted(trips.items(), key=lambda kv: -kv[1])],
        "budgets": budgets, "budget_total": budget_total,
        "income": R(income) if income else None,
        "savings": R(income - total) if income else None,
        "savings_rate": R(100 * (income - total) / income) if income else None,
        "upcoming": upcoming,
        "fx_unavailable": unavailable.summary(),
    }


# ---------------------------------------------------------------- trips
def trips_summary(conn, ccy: str = "CHF") -> dict:
    """Every trip, plus "Hometown trip" spending without a trip (grouped by month), like the sheet's
    "Cost per Trip Home to Italy" table."""
    ccy, alt = display_pair(conn, ccy)
    book = fx.rate_book(conn)
    raw = conn.execute(
        """SELECT e.id, e.name, e.trip_id, e.amount, e.currency, e.amount_chf, e.amount_eur, e.date, e.home_trip,
                  c.name AS category, c.color
           FROM expenses e JOIN categories c ON c.id = e.category_id
           WHERE e.deleted_at IS NULL ORDER BY e.date, e.id"""
    ).fetchall()
    if raw and (ccy not in ("CHF", "EUR") or alt not in ("CHF", "EUR")):
        book.prefetch(date.fromisoformat(min(r["date"] for r in raw)),
                      date.fromisoformat(max(r["date"] for r in raw)),
                      {c for c in (ccy, alt) if c not in ("CHF", "EUR")})
    unavailable = fxmeta.Unavailable()
    by_trip: dict[int, list[dict]] = defaultdict(list)
    untagged_rows: list[dict] = []
    for r in raw:
        row = dict(r)
        row["v"], v_missing = fxmeta.display_value(
            book, row["amount"], row["currency"], row["date"], ccy,
            row["amount_chf"], row["amount_eur"])
        if alt == ccy:
            row["alt"], alt_missing = row["v"], v_missing
        else:
            row["alt"], alt_missing = fxmeta.display_value(
                book, row["amount"], row["currency"], row["date"], alt,
                row["amount_chf"], row["amount_eur"])
        row["display_missing"] = v_missing
        if v_missing:
            unavailable.add_row(row)
        if v_missing or alt_missing:
            row["fx_missing"] = v_missing or alt_missing
        if row["trip_id"] is not None:
            by_trip[row["trip_id"]].append(row)
        elif row["home_trip"]:
            untagged_rows.append(row)
    out = []
    for t in conn.execute("SELECT * FROM trips ORDER BY LOWER(name)").fetchall():
        exps = by_trip.get(t["id"], [])
        span = conn.execute(
            "SELECT MIN(a.day), MAX(a.day) FROM daily_allocation a JOIN expenses e ON e.id = a.expense_id "
            "WHERE e.trip_id = ? AND e.deleted_at IS NULL",
            (t["id"],),
        ).fetchone()
        start = t["start_date"] or span[0]
        end = t["end_date"] or span[1]
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1 if start and end else None
        missing_children = [e for e in exps if e.get("fx_missing")]
        v_values = [e["v"] for e in exps if e["v"] is not None]
        alt_values = [e["alt"] for e in exps if e["alt"] is not None]
        tot = sum(v_values) if v_values else (0.0 if not exps else None)
        alt_tot = sum(alt_values) if alt_values else (0.0 if not exps else None)
        cats: dict[str, list] = {}
        for e in exps:
            if e["v"] is not None:
                cats.setdefault(e["category"], [e["color"], 0.0])[1] += e["v"]
        row = {
            "id": t["id"], "name": t["name"], "country": t["country"], "notes": t["notes"],
            "start_date": t["start_date"], "end_date": t["end_date"], "from": start, "to": end, "days": days,
            "count": len(exps), "value": R(tot) if tot is not None else None,
            "alt": R(alt_tot) if alt_tot is not None else None,
            "per_day": R(tot / days) if tot is not None and days else None,
            "first_payment": min((e["date"] for e in exps), default=None),
            "hometown": bool(t["hometown"]) or any(e["home_trip"] for e in exps),
            "by_category": [{"name": k, "color": c[0], "value": R(c[1])} for k, c in sorted(cats.items(), key=lambda kv: -kv[1][1])],
        }
        if tot is None:
            fxmeta.flag_field(row, "value", missing_children[0].get("fx_missing") if missing_children else None)
        if alt_tot is None:
            fxmeta.flag_field(row, "alt", missing_children[0].get("fx_missing") if missing_children else None)
        if tot is None or (days and tot is None):
            fxmeta.flag_field(row, "per_day", missing_children[0].get("fx_missing") if missing_children else None)
        if missing_children:
            row["incomplete"] = True
            row["fx_unavailable_count"] = len(missing_children)
            fxmeta.flag_row(row, missing_children[0].get("fx_missing"))
        out.append(row)
    out.sort(key=lambda x: x["from"] or "", reverse=True)
    untagged_map: dict[str, dict] = defaultdict(lambda: {"value": 0.0, "count": 0, "available": 0, "missing": None})
    for r in untagged_rows:
        m = r["date"][:7]
        entry = untagged_map[m]
        entry["count"] += 1
        if r["v"] is not None:
            entry["value"] += r["v"]
            entry["available"] += 1
        elif entry["missing"] is None:
            entry["missing"] = r.get("display_missing") or r.get("fx_missing")
    untagged = []
    for m, v in sorted(untagged_map.items(), reverse=True):
        item = {"month": m, "value": R(v["value"]) if v["available"] else None, "count": v["count"]}
        if not v["available"]:
            fxmeta.flag_field(item, "value", v["missing"])
        elif v["missing"]:
            item["incomplete"] = True
            fxmeta.flag_row(item, v["missing"])
        untagged.append(item)
    return {"ccy": ccy, "trips": out, "untagged_hometown": untagged,
            "overview": trips_overview(conn, out), "fx_unavailable": unavailable.summary()}


def trips_overview(conn, trips: list[dict]) -> dict:
    """All trips together: holidays, hometown visits, or both. Totals and per-day use every trip; the split by category
    only the trips entered expense by expense (with something besides a Travel line), so a trip saved as one
    Travel amount doesn't make food, hotels… look cheaper."""
    travel = {r[0] for r in conn.execute("SELECT name FROM categories WHERE is_travel = 1")}
    out = {}
    for key, keep in (("holidays", lambda t: not t["hometown"]), ("hometown", lambda t: t["hometown"]), ("all", lambda t: True)):
        # A trip whose converted value is entirely unavailable stays visible in
        # the trip list, but cannot contribute to an aggregate total.
        ts = [t for t in trips if keep(t) and t["count"] and t.get("value") is not None]
        if not ts:
            out[key] = None
            continue
        dated = [t for t in ts if t["days"]]
        days = sum(t["days"] for t in dated)
        detailed = [t for t in ts if any(c["name"] not in travel for c in t["by_category"])]
        d_days = sum(t["days"] or 0 for t in detailed)
        cats: dict[str, list] = {}
        for t in detailed:
            for c in t["by_category"]:
                cats.setdefault(c["name"], [c["color"], 0.0])[1] += c["value"]
        d_total = sum(v for _, v in cats.values())
        out[key] = {
            "trips": len(ts), "total": R(sum(t["value"] for t in ts)), "per_trip": R(sum(t["value"] for t in ts) / len(ts)),
            "days": days, "avg_days": round(days / len(dated), 1) if dated else None,
            "per_day": R(sum(t["value"] for t in dated) / days) if days else None,
            "detailed": len(detailed), "detailed_names": [t["name"] for t in detailed],
            "simple_names": [t["name"] for t in ts if t not in detailed],
            "by_category": sorted(({
                "name": k, "color": col, "total": R(v), "per_trip": R(v / len(detailed)),
                "per_day": R(v / d_days) if d_days else None, "share": R(100 * v / d_total) if d_total else None,
            } for k, (col, v) in cats.items()), key=lambda x: -x["total"]),
            "detailed_total": R(d_total), "detailed_per_trip": R(d_total / len(detailed)) if detailed else None,
            "detailed_per_day": R(d_total / d_days) if d_days else None,
        }
    return out


# ---------------------------------------------------------------- payment methods table (Spese Carte)
def cards_table(conn, start_month: str, end_month: str, ccy: str = "CHF") -> dict:
    """Month x payment method (cards, bank accounts, cash…), by payment date. Only methods used in the period."""
    months = months_between(start_month, end_month)
    start, end = month_bounds(start_month)[0].isoformat(), month_bounds(end_month)[1].isoformat()
    facts = load_facts(conn, "paid", start, end, ccy)
    unavailable = fxmeta.Unavailable()
    unavailable.merge(facts)
    used = {f.payment_method_id for f in facts if f.v is not None}
    cards = [dict(r) for r in conn.execute(
        "SELECT id, name, archived, cashback_pct FROM payment_methods ORDER BY sort, LOWER(name)")]
    cards = [c for c in cards if c["id"] in used]
    table = {m: defaultdict(float) for m in months}
    trip_names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM trips")}
    trip_view = {m: defaultdict(float) for m in months}
    cashback = {m: 0.0 for m in months}
    # Cashback per payment method over the period (any method with a rate, card or not).
    cb: dict[int, list] = {}
    for f in facts:
        m = month_of(f.day)
        _add(cashback, m, f.cashback)
        if f.v is None:
            continue
        if f.cashback_pct:
            x = cb.setdefault(f.payment_method_id, [f.pm_name, f.cashback_pct, 0.0, 0.0, 0])
            x[2] += f.v
            x[3] += f.cashback
            x[4] += 1
        table[m]["__none__" if f.payment_method_id is None else f.payment_method_id] += f.v
        if f.trip_id:
            trip_view[m][trip_names.get(f.trip_id, "?")] += f.v
    rows = []
    for m in reversed(months):
        vals = {c["name"]: R(table[m].get(c["id"], 0.0)) for c in cards}
        rows.append({"month": m, "methods": vals, "total": R(sum(table[m].values())),
                     "no_method": R(table[m].get("__none__", 0.0)),
                     "cashback": R(cashback[m]),
                     "trips": [{"name": k, "value": R(v)} for k, v in sorted(trip_view[m].items(), key=lambda kv: -kv[1])]})
    # Methods with a cashback rate but no payment in the period are listed too, with 0.
    for r in conn.execute("SELECT id, name, cashback_pct FROM payment_methods WHERE cashback_pct > 0 AND archived = 0"):
        cb.setdefault(r["id"], [r["name"], r["cashback_pct"], 0.0, 0.0, 0])
    n_months = len(months)
    cashback_rows = sorted(
        ({"id": k, "name": v[0], "pct": v[1], "spent": R(v[2]), "cashback": R(v[3]), "count": v[4],
          "per_month": R(v[3] / n_months) if n_months else None} for k, v in cb.items()),
        key=lambda x: -x["cashback"])
    return {"ccy": ccy, "methods": [c["name"] for c in cards], "ids": {c["name"]: c["id"] for c in cards}, "rows": rows,
            "cashback": cashback_rows, "cashback_total": R(sum(cashback.values())),
            "fx_unavailable": unavailable.summary()}


# ---------------------------------------------------------------- statement check
def statement_period(period: str, cycle_day: int) -> tuple[date, date]:
    """Statement 'YYYY-MM' with billing day d covers d of the previous month to d-1 of this month (d=1: calendar month)."""
    if cycle_day <= 1:
        return month_bounds(period)
    y, m = map(int, period.split("-"))
    end = date(y, m, min(cycle_day, calendar.monthrange(y, m)[1])) - timedelta(days=1)
    py, pm_ = (y, m - 1) if m > 1 else (y - 1, 12)
    start = date(py, pm_, min(cycle_day, calendar.monthrange(py, pm_)[1]))
    return start, end


def reconcile(conn, periods: int = 12) -> dict:
    """For each card (payment method) and statement period: what the app recorded, in the card's currency,
    vs the statement total you typed."""
    cards = [dict(r) for r in conn.execute(
        "SELECT id, name, currency, cycle_day FROM payment_methods WHERE is_card = 1 AND archived = 0 ORDER BY sort, LOWER(name)")]
    cur = today().isoformat()[:7]
    plist = [add_months(cur, -k) for k in range(periods)]
    stmts = {(r["payment_method_id"], r["period"]): dict(r) for r in conn.execute("SELECT * FROM statements")}
    out = []
    book = fx.rate_book(conn)
    unavailable = fxmeta.Unavailable()
    for c in cards:
        target = currencies.normalise(c["currency"])
        exp_rows = conn.execute(
            """SELECT id, name, date, amount, currency, amount_chf, amount_eur FROM expenses
               WHERE payment_method_id = ? AND deleted_at IS NULL""", (c["id"],)
        ).fetchall()
        if exp_rows and target not in ("CHF", "EUR"):
            book.prefetch(date.fromisoformat(min(r["date"] for r in exp_rows)),
                          date.fromisoformat(max(r["date"] for r in exp_rows)), {target})
        rows = []
        for p in plist:
            s, e = statement_period(p, c["cycle_day"])
            # statement periods can straddle months; sum every expense day in range
            total, count = 0.0, 0
            period_unavailable = fxmeta.Unavailable()
            period_missing = None
            for r in exp_rows:
                if s.isoformat() <= r["date"] <= e.isoformat():
                    value, missing = fxmeta.display_value(
                        book, r["amount"], r["currency"], r["date"], target,
                        r["amount_chf"], r["amount_eur"])
                    if value is None:
                        unavailable.add_row(r)
                        period_unavailable.add_row(r)
                        period_missing = period_missing or missing
                        continue
                    total += value
                    count += 1
            st = stmts.get((c["id"], p))
            # An all-unavailable period has no recorded total; a partially
            # available period keeps the sum of its known rows.
            recorded = R(total) if count or not period_unavailable else None
            diff = R(st["amount"] - recorded) if st and recorded is not None else None
            ok = None if st is None or recorded is None else abs(diff) <= max(1.0, 0.01 * abs(st["amount"]))
            row = {"period": p, "from": s.isoformat(), "to": e.isoformat(), "count": count, "recorded": recorded,
                   "statement": st["amount"] if st else None, "notes": st["notes"] if st else None,
                   "diff": diff, "ok": ok}
            if period_unavailable:
                row["incomplete"] = True
                row["fx_unavailable"] = period_unavailable.summary()
                if recorded is None:
                    fxmeta.flag_field(row, "recorded", period_missing)
                    fxmeta.flag_field(row, "diff", period_missing)
            rows.append(row)
        out.append({"id": c["id"], "name": c["name"], "currency": c["currency"], "cycle_day": c["cycle_day"], "periods": rows})
    return {"cards": out, "periods": plist, "fx_unavailable": unavailable.summary()}


# ---------------------------------------------------------------- budgets editor
def budget_overview(conn, ccy: str | None = None) -> dict:
    """Current budgets plus the average of the last 6 complete months per category, as a starting point."""
    ccy = currencies.normalise(ccy) or currencies.get_config(conn)["primary"]
    cur = today().isoformat()[:7]
    six = [add_months(cur, -k) for k in range(1, 7)]
    first, _ = data_bounds(conn)
    six = [m for m in six if first and m >= first[:7]]
    avg: dict[int, float] = defaultdict(float)
    total_avg = 0.0
    unavailable = fxmeta.Unavailable()
    if six:
        lo, hi = month_bounds(six[-1])[0], month_bounds(six[0])[1]
        avg_facts = load_facts(conn, "spread", lo.isoformat(), hi.isoformat(), ccy)
        unavailable.merge(avg_facts)
        for f in avg_facts:
            if f.v is not None:
                avg[f.category_id] += f.v / len(six)
                total_avg += f.v / len(six)
    budgets = {r["category_id"]: dict(r) for r in conn.execute("SELECT * FROM budgets")}
    rows = []
    for c in conn.execute("SELECT id, name, color, archived FROM categories ORDER BY sort, LOWER(name)"):
        b = budgets.get(c["id"])
        rows.append({"category_id": c["id"], "name": c["name"], "color": c["color"], "archived": c["archived"],
                     "amount": b["amount"] if b else None, "currency": b["currency"] if b else ccy,
                     "avg6": R(avg.get(c["id"], 0.0))})
    r = conn.execute("SELECT value FROM settings WHERE key = 'budget_total'").fetchone()
    total = json.loads(r[0]) if r and r[0] else None
    return {"ccy": ccy, "categories": rows, "total": total, "total_avg6": R(total_avg),
            "months_used": len(six), "fx_unavailable": unavailable.summary()}
