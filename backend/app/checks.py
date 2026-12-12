"""Data-quality checks shown in Settings > Checks."""
from __future__ import annotations

from datetime import date

from . import currencies
from .db import Connection


def _days_apart(a: str, b: str) -> int:
    """Absolute day difference, or 0 for malformed values (SQLite returned NULL)."""
    try:
        return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)
    except (TypeError, ValueError):
        return 0


def _same_shop(a: str, b: str) -> bool:
    """Conservative variant detector: a leading qualifier or a plural 's'."""
    if a == b or len(a) < 4 or len(b) < 4:
        return False
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if longer.endswith(" " + shorter):
        return True
    if longer == shorter + "s":
        return True
    return False


def run_checks(conn: Connection) -> list[dict]:
    out: list[dict] = []

    def add(kind: str, title: str, hint: str, ids: list[int] | None = None, extra: list | None = None):
        if ids or extra:
            out.append({"kind": kind, "title": title, "hint": hint, "expense_ids": ids or [], "items": extra or []})

    # Missing payment method, from the first day you started recording them.
    first = conn.execute(
        "SELECT MIN(date) FROM expenses WHERE payment_method_id IS NOT NULL AND deleted_at IS NULL"
    ).fetchone()[0]
    if first:
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM expenses WHERE payment_method_id IS NULL AND date >= ? "
            "AND deleted_at IS NULL ORDER BY date", (first,))]
        add("no_payment_method", f"{len(ids)} expense(s) since {first} without a payment method",
            "They show as \"No method\" on the Payment methods page.", ids)

    ids = [r[0] for r in conn.execute(
        "SELECT id FROM expenses WHERE home_trip = 1 AND trip_id IS NULL AND deleted_at IS NULL ORDER BY date"
    )]
    add("hometown_no_trip", f"{len(ids)} 'Hometown trip' expense(s) without a trip",
        "Tag them with a trip (e.g. Rome 12/2026) so each visit home shows in Trips.", ids)

    rows = conn.execute(
        "SELECT id, date, covers_from FROM expenses "
        "WHERE covers_from IS NOT NULL AND deleted_at IS NULL ORDER BY date"
    ).fetchall()
    ids = [r["id"] for r in rows if _days_apart(r["covers_from"], r["date"]) > 200]
    add("covers_far", f"{len(ids)} expense(s) whose 'Covers from' is more than 200 days from the payment date",
        "Often a day/month mix-up (e.g. 01/07 read as 7 January).", ids)

    ids = [r[0] for r in conn.execute(
        """SELECT e.id FROM expenses e JOIN (
               SELECT date, LOWER(name) AS n, amount, currency FROM expenses
               WHERE deleted_at IS NULL
               GROUP BY date, LOWER(name), amount, currency HAVING COUNT(*) > 1) d
           ON d.date = e.date AND d.n = LOWER(e.name) AND d.amount = e.amount AND d.currency = e.currency
           WHERE e.deleted_at IS NULL
           ORDER BY e.date, e.name""")]
    add("duplicates", f"{len(ids)} possible duplicate(s) (same day, shop and amount)",
        "Fine if you really paid twice; otherwise delete one.", ids)

    # Similar shop names: "Market" / "Parking Market" / "Markets".
    # Conservative: a leading qualifier or a plural 's', with both spellings used
    # at least twice.  The UI shows the variant names and links to their rows.
    rows = conn.execute(
        "SELECT id, name FROM expenses WHERE deleted_at IS NULL ORDER BY name"
    ).fetchall()
    shops: dict[str, dict] = {}
    for r in rows:
        display = (r["name"] or "").strip()
        key = " ".join(display.lower().split())
        if not key:
            continue
        entry = shops.setdefault(key, {"display": display, "ids": [], "count": 0})
        entry["ids"].append(r["id"])
        entry["count"] += 1
    keys = list(shops)
    parent = {k: k for k in keys}

    def find(k: str) -> str:
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            if _same_shop(a, b):
                union(a, b)
    groups: dict[str, list[str]] = {}
    for k in keys:
        groups.setdefault(find(k), []).append(k)
    variants = [g for g in groups.values() if len(g) > 1 and sum(shops[k]["count"] for k in g) >= 3]
    variants.sort(key=lambda g: -sum(shops[k]["count"] for k in g))
    for group in variants:
        labels = ", ".join(
            f"{shops[k]['display']} ({shops[k]['count']})"
            for k in sorted(group, key=lambda k: -shops[k]["count"])
        )
        ids = [i for k in group for i in shops[k]["ids"]]
        add("shop_variants", f"{len(group)} similar shop names",
            f"Possible variants: {labels}. Rename them to one spelling so shop totals and top lists don't split.",
            ids)

    rows = conn.execute(
        """SELECT e.id, t.name AS trip FROM expenses e LEFT JOIN trips t ON t.id = e.trip_id
           WHERE (e.country IS NULL OR e.country = '') AND e.deleted_at IS NULL ORDER BY e.date""").fetchall()
    trips = sorted({r["trip"] for r in rows if r["trip"]})
    hint = "They show as \"Unknown\" in Spending by country."
    if trips:
        hint += f" Trips without a country: {', '.join(trips)}. Set it in Trips › Edit and all their expenses get it."
    add("no_country", f"{len(rows)} expense(s) without a country", hint, [r["id"] for r in rows])

    ids = [r[0] for r in conn.execute(
        "SELECT id FROM expenses WHERE amount <= 0 AND deleted_at IS NULL ORDER BY date"
    )]
    add("zero", f"{len(ids)} expense(s) with zero or negative amount", "Refunds are fine; zeros are usually typos.", ids)

    # Currency configuration sanity: only report when the settings actually hold
    # a value; missing keys intentionally mean the safe CHF/EUR default.
    stored = {r[0]: r[1] for r in conn.execute(
        "SELECT key, value FROM settings WHERE key IN (?, ?)",
        (currencies.PRIMARY_KEY, currencies.SECONDARY_KEY),
    )}
    if stored:
        try:
            currencies.validate_config(
                stored.get(currencies.PRIMARY_KEY) or currencies.DEFAULT_PRIMARY,
                stored.get(currencies.SECONDARY_KEY),
            )
        except currencies.CurrencyConfigError as exc:
            add("currency_config", "The configured currencies are not valid",
                f"{exc}. Open Settings > Currencies and choose a supported pair.", extra=[str(exc)])
    return out
