"""Import the "Expenses" tab of the Google Sheet (File > Download > CSV) or a CSV exported by this app."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date

from . import allocation, audit, currencies, fx
from .db import Connection, now_iso, sync_hometown, touch

# Accepted header names (lower-case) -> field. Both the sheet's headers and this app's export headers work.
HEADERS = {
    "name": "name", "shop": "name",
    "amount": "amount",
    "category": "category",
    "currency": "currency",
    "date": "date",
    "chfeur": "fx", "fx_chf_eur": "fx", "fx": "fx",
    "notes": "notes",
    "days": "days",
    "covers from": "covers_from", "covers_from": "covers_from",
    "trip": "trip",
    "payment method": "payment_method", "payment_method": "payment_method",
    "hometown trip": "home_trip", "home trip": "home_trip", "home_trip": "home_trip",
    "in italy": "home_trip", "in_italy": "home_trip",  # the sheet's original column name
    "country": "country", "paese": "country",
    # Informational export column; rates are recomputed from the original
    # amount/currency so an import never trusts a converted value.
    "fx status": "fx_status",
}
REQUIRED = ("name", "amount", "currency", "date", "category")

_ISO = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")
_DMY = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})")


def parse_number(text: str) -> float | None:
    s = (text or "").strip().replace(" ", "").replace(" ", "").replace("'", "")
    s = re.sub(r"[^\d,.\-]", "", s)
    if not s or s in "-.,":
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):  # 1.920,00
            s = s.replace(".", "").replace(",", ".")
        else:  # 1,920.00
            s = s.replace(",", "")
    elif "," in s:
        if re.fullmatch(r"-?\d{1,3}(,\d{3})+", s):  # 1,920
            s = s.replace(",", "")
        else:  # 22,16
            s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def parse_date(text: str) -> tuple[str | None, bool]:
    """Return (YYYY-MM-DD, was_day_first). Day-first (DD/MM/YYYY) is assumed for non-ISO dates."""
    s = (text or "").strip()
    if not s:
        return None, False
    m = _ISO.match(s)
    if m:
        y, mo, d = map(int, m.groups())
        return date(y, mo, d).isoformat(), False
    m = _DMY.match(s)
    if m:
        d, mo, y = map(int, m.groups())
        return date(y, mo, d).isoformat(), True
    raise ValueError(f"unrecognised date '{s}'")


def guess_country(currency: str, home_trip: bool, has_trip: bool) -> str | None:
    """Used when the file has no Country column: hometown trips are Italy, everyday CHF is Switzerland,
    everyday EUR is France (cross-border shopping). Other currencies and trips stay unknown."""
    if home_trip:
        return "IT"
    if has_trip:
        return None
    if currency == "CHF":
        return "CH"
    if currency == "EUR":
        return "FR"
    return None


def clean_country(text: str | None) -> str | None:
    s = (text or "").strip()
    return s.upper() if len(s) <= 3 else s[:40] if s else None


def parse_bool(text: str) -> bool:
    return (text or "").strip().lower() in ("true", "vero", "1", "yes", "y", "x", "si", "sì", "✓")


@dataclass
class Report:
    rows_read: int = 0
    imported: int = 0
    skipped_duplicates: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    new_categories: list[str] = field(default_factory=list)
    new_payment_methods: list[str] = field(default_factory=list)
    new_trips: list[str] = field(default_factory=list)
    countries_guessed: int = 0
    first_date: str | None = None
    last_date: str | None = None
    total_chf: float = 0.0
    dry_run: bool = True
    mode: str = "append"


def _lookup(conn, table: str, name: str, created: list[str], extra_cols: dict | None = None) -> int:
    row = conn.execute(f"SELECT id FROM {table} WHERE LOWER(name) = LOWER(?)", (name,)).fetchone()
    if row:
        return row[0]
    cols = {"name": name, **(extra_cols or {})}
    new_id = conn.insert(table, cols)
    created.append(name)
    return new_id


def import_csv(conn: Connection, data: bytes, mode: str = "append", dry_run: bool = True) -> Report:
    """mode='append' skips rows already present (same date, name, amount, currency); mode='replace' wipes expenses first."""
    if mode not in ("append", "replace"):
        raise ValueError("mode must be 'append' or 'replace'")
    rep = Report(dry_run=dry_run, mode=mode)
    text = data.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    try:
        header = next(reader)
    except StopIteration:
        rep.errors.append("The file is empty.")
        return rep
    cols: dict[str, int] = {}
    for i, h in enumerate(header):
        key = HEADERS.get(h.strip().lower())
        if key and key not in cols:
            cols[key] = i
    missing = [c for c in REQUIRED if c not in cols]
    if missing:
        rep.errors.append(f"Missing column(s): {', '.join(missing)}. Found: {', '.join(header)}")
        return rep

    def get(row, key):
        i = cols.get(key)
        return row[i].strip() if i is not None and i < len(row) else ""

    currency_config = currencies.get_config(conn)
    conn.execute("SAVEPOINT import_csv")
    try:
        if mode == "replace":
            # "Replace" means replacing the live list, not destroying data:
            # move current expenses to Recently deleted, with a normal audit
            # entry, and leave anything already trashed untouched.
            old_rows = [dict(r) for r in conn.execute(
                "SELECT * FROM expenses WHERE deleted_at IS NULL"
            )]
            if old_rows:
                stamp = now_iso()
                ids = [r["id"] for r in old_rows]
                marks = ",".join("?" * len(ids))
                conn.execute(
                    f"UPDATE expenses SET deleted_at = ? WHERE id IN ({marks})",
                    [stamp] + ids,
                )
                conn.execute(
                    f"DELETE FROM daily_allocation WHERE expense_id IN ({marks})", ids
                )
                for old in old_rows:
                    audit.record_expense(
                        conn, "delete", old, audit.expense_snapshot(conn, old["id"])
                    )

        existing = set()
        if mode == "append":
            for r in conn.execute(
                "SELECT date, name, amount, currency FROM expenses WHERE deleted_at IS NULL"
            ):
                existing.add((r[0], r[1].lower(), round(r[2], 2), r[3]))
        day_first_rows: list[int] = []
        new_ids: list[int] = []
        fx_seen: dict[str, float] = {}
        # (expense id, date, amount, currency, line number, name) needing a rate
        pending_fx: list[tuple[int, str, float, str, int, str]] = []

        for line_no, row in enumerate(reader, start=2):
            if not any(c.strip() for c in row):
                continue
            rep.rows_read += 1
            name = get(row, "name")
            try:
                amount = parse_number(get(row, "amount"))
                currency = currencies.normalise(get(row, "currency")) or currency_config["primary"]
                day, day_first = parse_date(get(row, "date"))
                covers, cov_day_first = parse_date(get(row, "covers_from"))
                days_val = parse_number(get(row, "days"))
                rate = parse_number(get(row, "fx"))
            except ValueError as e:
                rep.errors.append(f"Line {line_no}: {e}")
                continue
            if not name or amount is None or not day:
                rep.errors.append(f"Line {line_no}: needs a name, an amount and a date")
                continue
            if not currencies.is_supported(currency):
                rep.errors.append(f"Line {line_no}: currency '{currency}' is not supported")
                continue
            if currency not in currency_config["enabled"]:
                rep.errors.append(f"Line {line_no}: currency '{currency}' is not enabled")
                continue
            if day_first or cov_day_first:
                day_first_rows.append(line_no)
            key = (day, name.lower(), round(amount, 2), currency)
            if mode == "append" and key in existing:
                rep.skipped_duplicates += 1
                continue
            existing.add(key)

            category = get(row, "category") or "Uncategorised"
            cat_id = _lookup(conn, "categories", category, rep.new_categories)
            pm_name = get(row, "payment_method")
            pm_id = _lookup(conn, "payment_methods", pm_name, rep.new_payment_methods, {"reviewed": 0}) if pm_name else None
            trip_name = get(row, "trip")
            trip_id = _lookup(conn, "trips", trip_name, rep.new_trips) if trip_name else None
            days = int(days_val) if days_val and days_val > 1 else None
            home_trip = parse_bool(get(row, "home_trip"))
            if "country" in cols:
                country = clean_country(get(row, "country"))
            else:
                country = guess_country(currency, home_trip, trip_id is not None)
                rep.countries_guessed += country is not None

            if rate and rate > 0 and currency in ("CHF", "EUR"):
                # The sheet's CHFEUR column only describes the canonical pair.
                fx_seen.setdefault(day, rate)
                chf, eur = fx.convert(amount, currency, rate)
            else:
                rate, chf, eur = None, None, None  # filled in below from the rate book

            new_id = conn.insert("expenses", {
                "id": audit.next_expense_id(conn),
                "name": name, "amount": amount, "currency": currency, "date": day,
                "fx_chf_eur": rate, "amount_chf": chf, "amount_eur": eur, "category_id": cat_id,
                "notes": get(row, "notes") or None, "days": days,
                "covers_from": covers if covers and covers != day else None,
                "trip_id": trip_id, "payment_method_id": pm_id,
                "home_trip": int(home_trip), "country": country,
            })
            new_ids.append(new_id)
            if chf is None or eur is None:
                pending_fx.append((new_id, day, amount, currency, line_no, name))
            if covers and abs((date.fromisoformat(covers) - date.fromisoformat(day)).days) > 200:
                rep.warnings.append(f"Line {line_no} ({name}, {day}): 'Covers From' {covers} is far from the payment date")

        # Rates from the sheet become the cached history (so old dates never need the network).
        for d, r in fx_seen.items():
            fx.store(conn, d, r, "sheet")
        book = fx.rate_book(conn, allow_network=not dry_run)
        if pending_fx and not dry_run:
            # One prefetch per currency for the whole file, then in-memory lookups.
            all_dates = sorted(p[1] for p in pending_fx)
            book.prefetch(date.fromisoformat(all_dates[0]), date.fromisoformat(all_dates[-1]),
                          {p[3] for p in pending_fx} | {"CHF", "EUR"})
            book.allow_network = False
        for eid, d, amount, currency, line_no, name in pending_fx:
            rate, chf, eur = book.canonical_amounts(amount, currency, d)
            if chf is None or eur is None:
                rate = chf = eur = None
                rep.warnings.append(
                    f"Line {line_no} ({name}, {d}): exchange rate unavailable for "
                    f"{currency} on {d}; imported with original amount, conversion pending"
                )
            conn.execute(
                "UPDATE expenses SET fx_chf_eur = ?, amount_chf = ?, amount_eur = ? WHERE id = ?", (rate, chf, eur, eid)
            )

        if rep.countries_guessed:
            rep.warnings.append(f"No Country column: country guessed for {rep.countries_guessed} rows "
                                "(hometown trip = IT, CHF = CH, EUR = FR; other currencies and trips left empty). "
                                "Fix any with bulk edit.")
        if day_first_rows:
            shown = ", ".join(map(str, day_first_rows[:15])) + ("…" if len(day_first_rows) > 15 else "")
            rep.warnings.append(
                f"{len(day_first_rows)} line(s) had dates written as DD/MM/YYYY and were read day-first: lines {shown}"
            )
        rep.imported = len(new_ids)
        if new_ids:
            marks = ",".join("?" * len(new_ids))
            r = conn.execute(
                f"SELECT MIN(date), MAX(date), COALESCE(SUM(amount_chf), 0) FROM expenses WHERE id IN ({marks})", new_ids
            ).fetchone()
            rep.first_date, rep.last_date, rep.total_chf = r[0], r[1], round(r[2], 2)
        if dry_run:
            conn.execute("ROLLBACK TO import_csv")
        else:
            allocation.rebuild(conn, None if mode == "replace" else new_ids)
            # sync_hometown can also change existing rows (a newly imported
            # hometown expense marks its whole trip). Snapshot the rows it may
            # touch so those indirect edits are part of the audit trail too.
            sync_candidates = [dict(r) for r in conn.execute(
                "SELECT * FROM expenses WHERE home_trip = 0 AND deleted_at IS NULL "
                "AND trip_id IS NOT NULL AND ("
                "trip_id IN (SELECT id FROM trips WHERE hometown = 1) "
                "OR trip_id IN (SELECT trip_id FROM expenses WHERE home_trip = 1 "
                "AND trip_id IS NOT NULL AND deleted_at IS NULL))"
            )]
            new_id_set = set(new_ids)
            sync_hometown(conn)
            for old in sync_candidates:
                if old["id"] in new_id_set:
                    continue
                new = audit.expense_snapshot(conn, old["id"])
                if new is not None and new != old:
                    audit.record_expense(conn, "update", old, new)
            for new_id in new_ids:
                audit.record_expense(
                    conn, "create", None, audit.expense_snapshot(conn, new_id)
                )
            touch(conn)
        conn.execute("RELEASE import_csv")
        if not dry_run:
            conn.commit()
    except Exception:
        conn.execute("ROLLBACK TO import_csv")
        conn.execute("RELEASE import_csv")
        raise
    return rep


EXPORT_HEADER = ["Name", "Amount", "Category", "Currency", "Date", "CHFEUR", "CHF Price", "EUR Price", "Notes",
                 "Days", "Covers From", "Trip", "Payment Method", "Hometown trip", "Country", "FX Status"]


def export_csv(conn: Connection) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(EXPORT_HEADER)
    q = """SELECT e.*, c.name AS category, t.name AS trip, p.name AS pm
           FROM expenses e JOIN categories c ON c.id = e.category_id
           LEFT JOIN trips t ON t.id = e.trip_id LEFT JOIN payment_methods p ON p.id = e.payment_method_id
           WHERE e.deleted_at IS NULL
           ORDER BY e.date, e.id"""
    for r in conn.execute(q):
        unavailable = (r["fx_chf_eur"] is None or r["amount_chf"] is None
                       or r["amount_eur"] is None)
        w.writerow([
            r["name"], f"{r['amount']:.2f}", r["category"], r["currency"], r["date"],
            f"{r['fx_chf_eur']:.6f}" if r["fx_chf_eur"] is not None else "",
            f"{r['amount_chf']:.2f}" if r["amount_chf"] is not None else "",
            f"{r['amount_eur']:.2f}" if r["amount_eur"] is not None else "",
            r["notes"] or "", r["days"] or "",
            r["covers_from"] or "", r["trip"] or "", r["pm"] or "", "TRUE" if r["home_trip"] else "FALSE",
            r["country"] or "", "unavailable" if unavailable else "ok",
        ])
    return out.getvalue()


def export_income_csv(conn: Connection) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date", "Name", "Amount", "Currency", "CHFEUR", "CHF", "EUR", "Notes", "FX Status"])
    for r in conn.execute("SELECT * FROM income ORDER BY date, id"):
        unavailable = (r["fx_chf_eur"] is None or r["amount_chf"] is None
                       or r["amount_eur"] is None)
        w.writerow([
            r["date"], r["name"], f"{r['amount']:.2f}", r["currency"],
            f"{r['fx_chf_eur']:.6f}" if r["fx_chf_eur"] is not None else "",
            f"{r['amount_chf']:.2f}" if r["amount_chf"] is not None else "",
            f"{r['amount_eur']:.2f}" if r["amount_eur"] is not None else "",
            r["notes"] or "", "unavailable" if unavailable else "ok",
        ])
    return out.getvalue()
