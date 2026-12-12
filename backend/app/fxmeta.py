"""Shared metadata for converted values whose exchange rate is unavailable.

The FX core owns rate lookup and conversion.  This module owns the API-facing
bookkeeping: identifying the missing pair, marking ``<field>_unavailable`` on
rows, and collecting the affected original rows for a response-level
``fx_unavailable`` summary.  It deliberately has no web/framework dependencies
so every read surface can use the same helpers.
"""
from __future__ import annotations

from collections import OrderedDict
from typing import Any, Iterable

from . import fx


def missing_rate(base: str, quote: str, day: str) -> dict:
    """The contract's ``fx_missing`` object for one unavailable rate."""
    return {"base": (base or "").upper(), "quote": (quote or "").upper(), "date": day}


def missing_for(currency: str, target: str, day: str,
                amount_chf: float | None, amount_eur: float | None) -> dict | None:
    """Infer which rate made a display conversion unavailable.

    Canonical generic conversions need ``currency -> CHF``.  A non-canonical
    display target additionally needs ``CHF -> target``.  Identity conversions
    are always available, even when the stored canonical value is NULL.
    """
    currency = (currency or "").upper()
    target = (target or "").upper()
    if not currency or not target or currency == target:
        return None
    if target in ("CHF", "EUR"):
        # The converted value is one of the stored canonical columns.
        return missing_rate(currency, "CHF", day)
    if amount_chf is None:
        return missing_rate(currency, "CHF", day)
    return missing_rate("CHF", target, day)


def missing_canonical(currency: str, day: str, amount_chf: float | None,
                      amount_eur: float | None) -> dict | None:
    """Name the first rate that makes a stored canonical pair unavailable.

    Generic rows first need ``<currency> -> CHF``; CHF/EUR rows (and generic
    rows whose CHF value is already known) need the canonical ``CHF -> EUR``
    rate.  The pair is stored atomically today, so a generic row with no
    canonical values reports its missing currency/CHF rate.
    """
    currency = (currency or "").upper()
    if amount_chf is not None and amount_eur is not None:
        return None
    if currency in ("CHF", "EUR"):
        return missing_rate("CHF", "EUR", day)
    if amount_chf is None:
        return missing_rate(currency, "CHF", day)
    return missing_rate("CHF", "EUR", day)


def mark_canonical(row: dict, *, currency: str | None = None,
                  day: str | None = None, chf_field: str = "amount_chf",
                  eur_field: str = "amount_eur") -> bool:
    """Attach write/read-row metadata for an unavailable canonical pair.

    Returns True when either stored converted value is NULL.  The original
    amount/currency are never touched.
    """
    currency = currency if currency is not None else row.get("currency")
    day = day if day is not None else row.get("date")
    chf, eur = row.get(chf_field), row.get(eur_field)
    if chf is not None and eur is not None:
        return False
    row["fx_unavailable"] = True
    if chf is None:
        row[f"{chf_field}_unavailable"] = True
    if eur is None:
        row[f"{eur_field}_unavailable"] = True
    flag_row(row, missing_canonical(currency or "", day or "", chf, eur))
    return True


def display_value(book: fx.RateBook, amount: float, currency: str, day: str,
                  target: str, amount_chf: float | None = None,
                  amount_eur: float | None = None) -> tuple[float | None, dict | None]:
    """Convert for a read surface, returning ``(value, fx_missing)``.

    ``display_amount_ex`` (package A) is preferred because it also reports the
    rate source.  The fallback keeps this module usable on the pre-P6.8 tree
    while package A is being integrated; a NULL result is still authoritative.
    """
    ex = getattr(fx, "display_amount_ex", None)
    if ex is not None:
        value, _source = ex(book, amount, currency, day, target, amount_chf, amount_eur)
    else:
        value = fx.display_amount(book, amount, currency, day, target, amount_chf, amount_eur)
    return value, (missing_for(currency, target, day, amount_chf, amount_eur)
                   if value is None else None)


def flag_field(row: dict, field: str, missing: dict | None) -> None:
    """Set a converted field to NULL and attach the contract's row metadata."""
    row[field] = None
    row[f"{field}_unavailable"] = True
    if missing and not row.get("fx_missing"):
        row["fx_missing"] = dict(missing)


def flag_row(row: dict, missing: dict | None) -> None:
    """Attach the first missing rate to a row that is incomplete."""
    if missing and not row.get("fx_missing"):
        row["fx_missing"] = dict(missing)


class Unavailable:
    """Ordered, de-duplicated collection of original rows excluded from totals."""

    def __init__(self) -> None:
        self._rows: "OrderedDict[tuple, dict]" = OrderedDict()

    def add(self, kind: str, id_: Any, name: str | None, amount: float | None,
            currency: str | None, day: str | None) -> None:
        key = (kind, id_)
        if key in self._rows:
            return
        self._rows[key] = {
            "kind": kind,
            "id": id_,
            "name": name if name is not None else "",
            "amount": amount,
            "currency": currency,
            "date": day,
        }

    def add_row(self, row: Any, *, kind: str = "expense", name: str | None = None,
                amount: str = "amount", currency: str = "currency",
                day: str = "date", id_: str = "id") -> None:
        """Add a sqlite-row/dict-like object using the contract's field names."""
        get = row.get if hasattr(row, "get") else lambda k, d=None: row[k] if k in row.keys() else d
        self.add(kind, get(id_), name if name is not None else get("name"),
                 get(amount), get(currency), get(day))

    def merge(self, source: Any) -> None:
        """Merge another collector, a response dict, or a tracked container."""
        if source is None:
            return
        if isinstance(source, Unavailable):
            for row in source._rows.values():
                self.add(row["kind"], row["id"], row["name"], row["amount"],
                         row["currency"], row["date"])
            return
        # TrackedDict/FactList carry the collector as an attribute, so the
        # attribute check must come before the dict/list branches.
        nested = getattr(source, "fx_unavailable", None)
        if nested is not None:
            self.merge(nested)
            return
        if isinstance(source, dict):
            if "fx_unavailable" in source:
                self.merge(source["fx_unavailable"])
            elif "rows" in source and "count" in source:
                for row in source.get("rows") or []:
                    if isinstance(row, dict):
                        self.add(row.get("kind", "expense"), row.get("id"),
                                 row.get("name"), row.get("amount"),
                                 row.get("currency"), row.get("date"))
            return
        if isinstance(source, (list, tuple, set)):
            for item in source:
                self.merge(item)

    def summary(self) -> dict:
        return {"count": len(self._rows), "rows": list(self._rows.values())}

    def __len__(self) -> int:
        return len(self._rows)

    def __bool__(self) -> bool:
        return bool(self._rows)


class TrackedDict(dict):
    """A dict that can carry an ``fx_unavailable`` collector out of a helper."""

    fx_unavailable: Unavailable | None = None


def attach(container: Any, unavailable: Unavailable) -> Any:
    container.fx_unavailable = unavailable
    return container


def summary(*sources: Any) -> dict:
    """Build one response-level summary from any number of sources."""
    out = Unavailable()
    for source in sources:
        out.merge(source)
    return out.summary()


def sum_available(rows: Iterable[dict], field: str) -> float:
    """Sum a converted field, excluding NULL/unavailable values (never 0-fill)."""
    return sum(row[field] for row in rows if row.get(field) is not None)