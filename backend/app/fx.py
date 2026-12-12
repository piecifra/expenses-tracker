"""Exchange rates from the ECB (via Frankfurter), cached in the database.

The historical CHF/EUR pair keeps its original ``fx_rates`` table and code
path.  Every other pair is cached in the generic ``fx_rates_ccy`` table.  A
per-connection :class:`RateBook` memoises lookups so a request that touches
many rows performs at most one fetch per currency/range instead of one per
row.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

import httpx

from .config import get_settings
from .currencies import normalise
from .db import Connection, today

log = logging.getLogger(__name__)


def _fetch_series_quotes(start: date, end: date, base: str, quotes: tuple[str, ...]) -> dict[str, dict[str, float]]:
    """Return ``{YYYY-MM-DD: {quote: rate}}`` for ECB business days."""
    s = get_settings()
    if not s.fx_enabled or not quotes:
        return {}
    url = f"{s.fx_url}/{start.isoformat()}..{end.isoformat()}"
    try:
        r = httpx.get(url, params={"base": base, "symbols": ",".join(quotes)}, timeout=8)
        r.raise_for_status()
        data = r.json()
        return {
            d: {q: float(values[q]) for q in quotes if q in values}
            for d, values in data.get("rates", {}).items()
        }
    except Exception as e:  # network down, API change... fall back to cached / default values
        log.warning("FX fetch failed for %s..%s (%s/%s): %s", start, end, base, quotes, e)
        return {}


def _fetch_series(start: date, end: date) -> dict[str, float]:
    """Return {YYYY-MM-DD: rate} for ECB business days between start and end (inclusive)."""
    series = _fetch_series_quotes(start, end, "CHF", ("EUR",))
    return {d: values["EUR"] for d, values in series.items() if "EUR" in values}


def _fetch_pair(day: date, base: str, quote: str) -> tuple[str, float] | None:
    s = get_settings()
    if not s.fx_enabled:
        return None
    try:
        r = httpx.get(
            f"{s.fx_url}/{day.isoformat()}",
            params={"base": base, "symbols": quote},
            timeout=8,
        )
        r.raise_for_status()
        data = r.json()
        return data["date"], float(data["rates"][quote])
    except Exception as e:
        log.warning("FX fetch failed for %s (%s/%s): %s", day, base, quote, e)
        return None


def _fetch_one(day: date) -> tuple[str, float] | None:
    return _fetch_pair(day, "CHF", "EUR")


def store(conn: Connection, day: str, rate: float, source: str = "ecb", overwrite: bool = False) -> None:
    sql = conn.dialect.upsert(
        "fx_rates", ["date", "chf_eur", "source"], ["date"],
        update_columns=["chf_eur", "source"], ignore=not overwrite,
    )
    conn.execute(sql, (day, rate, source))


def store_pair(conn: Connection, day: str, base: str, quote: str, rate: float,
               source: str = "ecb", overwrite: bool = False) -> None:
    """Cache one generic pair (quote units per 1 base unit)."""
    sql = conn.dialect.upsert(
        "fx_rates_ccy", ["date", "base", "quote", "rate", "source"],
        ["date", "base", "quote"],
        update_columns=["rate", "source"], ignore=not overwrite,
    )
    conn.execute(sql, (day, base, quote, rate, source))


def prefetch_range(conn: Connection, start: date, end: date) -> int:
    """Fill fx_rates (no commit) for every calendar day in [start, end]; weekends/holidays get the previous business day."""
    end = min(end, today())
    if start > end:
        return 0
    series = _fetch_series(start - timedelta(days=7), end)
    if not series:
        return 0
    n = 0
    last: float | None = None
    d = start - timedelta(days=7)
    while d <= end:
        key = d.isoformat()
        if key in series:
            last = series[key]
        if last is not None and d >= start:
            store(conn, key, last, "ecb")
            n += 1
        d += timedelta(days=1)
    return n  # caller commits


def prefetch_pair_range(conn: Connection, start: date, end: date, base: str, quote: str) -> int:
    """Fill fx_rates_ccy (no commit) for one pair over [start, end]."""
    base, quote = normalise(base), normalise(quote)
    end = min(end, today())
    if start > end or base == quote:
        return 0
    series = _fetch_series_quotes(start - timedelta(days=7), end, base, (quote,))
    if not series:
        return 0
    n = 0
    last: float | None = None
    d = start - timedelta(days=7)
    while d <= end:
        key = d.isoformat()
        values = series.get(key)
        if values and quote in values:
            last = values[quote]
        if last is not None and d >= start:
            store_pair(conn, key, base, quote, last, "ecb")
            n += 1
        d += timedelta(days=1)
    return n  # caller commits


def _stored_canonical(conn: Connection, key: str) -> tuple[float, str] | None:
    row = conn.execute("SELECT chf_eur, source FROM fx_rates WHERE date = ?", (key,)).fetchone()
    return (row[0], row[1]) if row else None


def _canonical_rate(conn: Connection, key: str, allow_network: bool = True) -> tuple[float, str]:
    """Rate (EUR per CHF) for a date. Returns (rate, source)."""
    row = _stored_canonical(conn, key)
    if row:
        return row
    if allow_network:
        got = _fetch_one(date.fromisoformat(key))
        if got:
            store(conn, key, got[1], "ecb")  # caller commits
            return got[1], "ecb"
    # Fallback: closest known rate, preferring earlier dates.
    row = conn.execute(
        "SELECT chf_eur FROM fx_rates WHERE date <= ? ORDER BY date DESC LIMIT 1", (key,)
    ).fetchone() or conn.execute("SELECT chf_eur FROM fx_rates ORDER BY date LIMIT 1").fetchone()
    if row:
        return row[0], "nearest"
    return get_settings().default_fx, "default"


def _stored_pair(conn: Connection, key: str, base: str, quote: str) -> tuple[float, str] | None:
    """A directly stored pair, its inverse, or the canonical CHF/EUR pair."""
    if base == quote:
        return 1.0, "identity"
    if base == "CHF" and quote == "EUR":
        return _stored_canonical(conn, key)
    if base == "EUR" and quote == "CHF":
        row = _stored_canonical(conn, key)
        return (1.0 / row[0], row[1]) if row else None
    row = conn.execute(
        "SELECT rate, source FROM fx_rates_ccy WHERE date = ? AND base = ? AND quote = ?",
        (key, base, quote),
    ).fetchone()
    if row:
        return row[0], row[1]
    row = conn.execute(
        "SELECT rate, source FROM fx_rates_ccy WHERE date = ? AND base = ? AND quote = ?",
        (key, quote, base),
    ).fetchone()
    if row:
        return 1.0 / row[0], row[1]
    return None


def _nearest_pair(conn: Connection, key: str, base: str, quote: str) -> tuple[float, str] | None:
    row = conn.execute(
        "SELECT rate, source FROM fx_rates_ccy WHERE base = ? AND quote = ? AND date <= ? "
        "ORDER BY date DESC LIMIT 1", (base, quote, key),
    ).fetchone() or conn.execute(
        "SELECT rate, source FROM fx_rates_ccy WHERE base = ? AND quote = ? ORDER BY date LIMIT 1",
        (base, quote),
    ).fetchone()
    if row:
        return row[0], row[1]
    row = conn.execute(
        "SELECT rate, source FROM fx_rates_ccy WHERE base = ? AND quote = ? AND date <= ? "
        "ORDER BY date DESC LIMIT 1", (quote, base, key),
    ).fetchone() or conn.execute(
        "SELECT rate, source FROM fx_rates_ccy WHERE base = ? AND quote = ? ORDER BY date LIMIT 1",
        (quote, base),
    ).fetchone()
    if row:
        return 1.0 / row[0], row[1]
    return None


def get_rate(conn: Connection, day: str | date, base: str = "CHF", quote: str = "EUR",
             allow_network: bool = True) -> tuple[float | None, str]:
    """Rate (quote units per 1 base unit) for a date. Returns (rate, source).

    The CHF/EUR pair is served by the historical ``fx_rates`` table; all
    other pairs use ``fx_rates_ccy`` and are fetched from Frankfurter with
    ``base``/``symbols`` when needed.  Stored inverse pairs and cross rates
    through CHF answer a request without any network call.  A generic pair
    that genuinely cannot be priced returns ``(None, "unavailable")``; the
    historical CHF/EUR path keeps its configured ``DEFAULT_FX`` fallback.
    """
    base, quote = normalise(base), normalise(quote)
    if base == quote:
        return 1.0, "identity"
    d = day if isinstance(day, date) else date.fromisoformat(str(day))
    d = min(d, today())
    key = d.isoformat()
    if base == "CHF" and quote == "EUR":
        return _canonical_rate(conn, key, allow_network)
    if base == "EUR" and quote == "CHF":
        rate, source = _canonical_rate(conn, key, allow_network)
        return 1.0 / rate, source

    hit = _stored_pair(conn, key, base, quote)
    if hit:
        return hit

    # A stored cross through CHF can answer without a fetch (including the
    # canonical CHF/EUR row when one leg is EUR).
    if base == "CHF":
        other = _stored_pair(conn, key, quote, "CHF")
        if other:
            return 1.0 / other[0], "derived"
    elif quote == "CHF":
        other = _stored_pair(conn, key, base, "CHF")
        if other:
            return other[0], "derived"
    else:
        base_chf = _stored_pair(conn, key, base, "CHF")
        quote_chf = _stored_pair(conn, key, quote, "CHF")
        if base_chf and quote_chf:
            return base_chf[0] / quote_chf[0], "derived"

    if allow_network:
        got = _fetch_pair(d, base, quote)
        if got:
            store_pair(conn, key, base, quote, got[1], "ecb")  # caller commits
            return got[1], "ecb"

    nearest = _nearest_pair(conn, key, base, quote)
    if nearest:
        return nearest[0], "nearest"
    return None, "unavailable"


def convert(amount: float, currency: str, rate: float) -> tuple[float, float]:
    """Return (amount_chf, amount_eur). rate = EUR per 1 CHF."""
    if currency == "CHF":
        return amount, amount * rate
    if currency == "EUR":
        return amount / rate, amount
    raise ValueError(f"Unsupported currency {currency}")


def convert_generic(amount: float, currency: str, rate_to_chf: float | None,
                    chf_eur_rate: float | None) -> tuple[float | None, float | None]:
    """Return (amount_chf, amount_eur) for any supported currency.

    ``rate_to_chf`` is CHF per 1 unit of ``currency``; ``chf_eur_rate`` is
    EUR per 1 CHF.  CHF/EUR keep the exact historical formulas.  A missing
    required rate propagates as ``(None, None)`` instead of a fabricated 1:1.
    """
    if currency == "CHF":
        if chf_eur_rate is None:
            return None, None
        return amount, amount * chf_eur_rate
    if currency == "EUR":
        if chf_eur_rate is None:
            return None, None
        return amount / chf_eur_rate, amount
    if rate_to_chf is None or chf_eur_rate is None:
        return None, None
    amount_chf = amount * rate_to_chf
    return amount_chf, amount_chf * chf_eur_rate


def canonical_amounts(conn: Connection, amount: float, currency: str, day: str,
                     allow_network: bool = True, chf_eur_rate: float | None = None,
                     book: "RateBook | None" = None) -> tuple[float | None, float | None, float | None]:
    """Return ``(fx_chf_eur, amount_chf, amount_eur)`` for any currency.

    The CHF/EUR rate stored on a row is always the canonical CHF→EUR rate;
    cross currencies additionally use their historical rate to CHF.  When the
    generic currency→CHF rate is unavailable the canonical amounts are
    ``(chf_eur_rate_or_None, None, None)``: the original amount/currency is
    never treated as if it were CHF.
    """
    currency = normalise(currency)
    book = book or rate_book(conn, allow_network=allow_network)
    if chf_eur_rate is None:
        chf_eur_rate = book.get_rate(day, "CHF", "EUR")[0]
    if currency in ("CHF", "EUR"):
        if chf_eur_rate is None:
            return None, None, None
        amount_chf, amount_eur = convert(amount, currency, chf_eur_rate)
    else:
        rate_to_chf = book.get_rate(day, currency, "CHF")[0]
        if rate_to_chf is None:
            return chf_eur_rate, None, None
        amount_chf, amount_eur = convert_generic(amount, currency, rate_to_chf, chf_eur_rate)
    return chf_eur_rate, amount_chf, amount_eur


def convert_any(conn: Connection, amount: float, currency: str, day: str,
                allow_network: bool = True, chf_eur_rate: float | None = None,
                book: "RateBook | None" = None) -> tuple[float | None, float | None]:
    """Convenience wrapper around :func:`canonical_amounts` (drops the rate)."""
    _, amount_chf, amount_eur = canonical_amounts(
        conn, amount, currency, day, allow_network=allow_network,
        chf_eur_rate=chf_eur_rate, book=book,
    )
    return amount_chf, amount_eur


def display_amount_ex(book: "RateBook", amount: float, currency: str, day: str,
                      target: str, amount_chf: float | None = None,
                      amount_eur: float | None = None) -> tuple[float | None, str]:
    """Convert a stored row amount and report the rate source.

    ``currency == target`` is always the original amount (identity), even if
    the row's canonical columns are NULL.  CHF/EUR use the stored canonical
    value and never recompute it: a NULL canonical is an explicit unavailable
    state.  Other targets need both the row's CHF canonical and a CHF→target
    rate; if either is missing the result is ``(None, "unavailable")``.
    """
    currency, target = normalise(currency), normalise(target)
    if currency == target:
        return amount, "identity"
    if target == "CHF":
        return (amount_chf, "stored") if amount_chf is not None else (None, "unavailable")
    if target == "EUR":
        return (amount_eur, "stored") if amount_eur is not None else (None, "unavailable")
    if amount_chf is None:
        return None, "unavailable"
    rate, source = book.get_rate(day, "CHF", target)
    if rate is None:
        return None, "unavailable"
    return amount_chf * rate, source


def display_amount(book: "RateBook", amount: float, currency: str, day: str,
                   target: str, amount_chf: float | None = None,
                   amount_eur: float | None = None) -> float | None:
    """Convert a stored row amount to a display currency, or None if unavailable."""
    return display_amount_ex(
        book, amount, currency, day, target, amount_chf, amount_eur
    )[0]


class RateBook:
    """Per-request/per-connection memo of exchange-rate lookups.

    ``prefetch`` downloads each needed currency's series for a date range in
    one request per currency, so importing or valuing many rows never causes
    one network call per row.
    """

    def __init__(self, conn: Connection, allow_network: bool = True):
        self.conn = conn
        self.allow_network = allow_network
        self._rates: dict[tuple[str, str, str], tuple[float | None, str]] = {}
        # code -> range already prefetched, so several stats sections in one
        # request do not repeat the same network download.
        self._prefetched: dict[str, tuple[date, date]] = {}

    def get_rate(self, day: str, base: str = "CHF", quote: str = "EUR") -> tuple[float | None, str]:
        key = (day, normalise(base), normalise(quote))
        if key not in self._rates:
            self._rates[key] = get_rate(
                self.conn, day, key[1], key[2], allow_network=self.allow_network
            )
        return self._rates[key]

    def prefetch(self, start: date, end: date, currencies: tuple[str, ...] | list[str] = ("CHF", "EUR")) -> None:
        if not self.allow_network:
            return
        wanted = {normalise(c) for c in currencies if normalise(c)}
        if "CHF" in wanted or "EUR" in wanted:
            done = self._prefetched.get("CHF/EUR")
            if not done or done[0] > start or done[1] < end:
                prefetch_range(self.conn, start, end)
                self._prefetched["CHF/EUR"] = (
                    min(done[0], start) if done else start,
                    max(done[1], end) if done else end,
                )
        for code in sorted(wanted - {"CHF", "EUR"}):
            done = self._prefetched.get(code)
            if done and done[0] <= start and done[1] >= end:
                continue
            prefetch_pair_range(self.conn, start, end, code, "CHF")
            self._prefetched[code] = (
                min(done[0], start) if done else start,
                max(done[1], end) if done else end,
            )

    def canonical_amounts(self, amount: float, currency: str, day: str,
                          chf_eur_rate: float | None = None) -> tuple[float | None, float | None, float | None]:
        return canonical_amounts(
            self.conn, amount, currency, day,
            allow_network=self.allow_network, chf_eur_rate=chf_eur_rate, book=self,
        )

    def convert_any(self, amount: float, currency: str, day: str,
                    chf_eur_rate: float | None = None) -> tuple[float | None, float | None]:
        _, amount_chf, amount_eur = self.canonical_amounts(amount, currency, day, chf_eur_rate)
        return amount_chf, amount_eur

    def display_amount_ex(self, amount: float, currency: str, day: str, target: str,
                          amount_chf: float | None = None,
                          amount_eur: float | None = None) -> tuple[float | None, str]:
        return display_amount_ex(
            self, amount, currency, day, target, amount_chf, amount_eur
        )

    def display_amount(self, amount: float, currency: str, day: str, target: str,
                      amount_chf: float | None = None,
                      amount_eur: float | None = None) -> float | None:
        return display_amount(
            self, amount, currency, day, target, amount_chf, amount_eur
        )


def rate_book(conn: Connection, allow_network: bool = True) -> RateBook:
    """The rate book for this connection/request (one connection per request)."""
    book = getattr(conn, "_fx_rate_book", None)
    if book is None or book.allow_network != allow_network:
        book = RateBook(conn, allow_network=allow_network)
        setattr(conn, "_fx_rate_book", book)
    return book