"""Fuel log in its own SQLite database (gas.db).

You enter: date, odometer (km), litres, price per litre, total price, currency (any two of the three amounts are enough).

Consumption is measured per stretch, from one fill-up to the next. The fuel a stretch used is what you put in at
the END of it: filling the tank back up replaces what you burned (full-tank method). So a stretch is only known at
the next fill-up; the stretch since the latest fill-up is "in progress".

    km      = odometer at the end - odometer at the start
    litres  = litres put in at the end (+ any partial fills with an unknown level in between)
              + (tank level after the start - tank level after the end) x tank size
    km/l    = km / litres,   l/100 km = 100 * litres / km,   cost per km = cost of those litres / km

With full tanks at both ends the level term is 0 and the tank size doesn't matter. When you don't fill to the top you
can say how full the tank is (3/4, 1/2, 1/4): with the tank size the stretch is estimated (marked as such). A partial
fill with an unknown level is carried over to the next fill-up with a known level.
"""
from __future__ import annotations

import csv
import io
import re
import statistics
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Iterator

from . import currencies, fx, fxmeta
from .config import get_settings
from .db import Connection, SchemaTooNewError, connect_fuel, get_fuel_db, get_fuel_database, now_iso_ms, today, upgrade  # noqa: F401
from .db.fuel_schema import SCHEMA
from .db.migrations import FUEL_LEGACY_V1, Migration
from .importer import parse_bool, parse_number

DEFAULT_TANK = 40.0

R = lambda x, n=2: round(x + 0.0, n)  # noqa: E731


def db_path() -> Path:
    s = get_settings()
    return s.gas_db_path


def connect(path: Path | str | None = None) -> Connection:
    return connect_fuel(path)


def _migrations() -> list[Migration]:
    # Read SCHEMA at call time so a caller/test can rehearse a new migration.
    return [
        Migration(i, "gas_schema" if i == 1 else f"gas_schema_v{i}", sql)
        for i, sql in enumerate(SCHEMA, start=1)
    ]


def effective_fuel_migrations(conn: Connection | None = None) -> list[Migration]:
    """The fuel migration list for the selected backend."""
    migrations = _migrations()
    backend = conn.dialect.name if conn is not None else get_fuel_database().dialect.name
    if backend == "postgresql":
        from .db.pg_migrations import PG_FUEL_BASELINE, PG_FUEL_FUTURE, with_future

        return with_future(PG_FUEL_BASELINE, migrations, PG_FUEL_FUTURE)
    return migrations


def migrate(conn: Connection):
    return upgrade(conn, effective_fuel_migrations(conn), name="gas", legacy_v1=FUEL_LEGACY_V1)


def init_db() -> None:
    conn = connect()
    try:
        migrate(conn)
    finally:
        conn.close()


def get_gas_db() -> Iterator[Connection]:
    yield from get_fuel_db()


def touch(conn: Connection) -> None:
    conn.execute(
        conn.dialect.upsert("settings", ["key", "value"], ["key"], update_columns=["value"]),
        ("last_modified", now_iso_ms()),
    )


def last_modified(conn: Connection) -> str:
    r = conn.execute("SELECT value FROM settings WHERE key = 'last_modified'").fetchone()
    return r[0] if r else "0"


def tank_size(conn: Connection) -> float:
    r = conn.execute("SELECT value FROM settings WHERE key = 'tank_liters'").fetchone()
    try:
        return float(r[0]) if r and r[0] else DEFAULT_TANK
    except ValueError:
        return DEFAULT_TANK


def set_tank_size(conn: Connection, liters: float) -> None:
    conn.execute(
        conn.dialect.upsert("settings", ["key", "value"], ["key"], update_columns=["value"]),
        ("tank_liters", str(liters)),
    )


# ------------------------------------------------------------------ amounts
def complete_amounts(liters: float | None, ppl: float | None, total: float | None) -> tuple[float, float, float]:
    """Fill in the missing one of litres / price per litre / total price."""
    if liters and ppl and not total:
        total = liters * ppl
    elif liters and total and not ppl:
        ppl = total / liters
    elif ppl and total and not liters:
        liters = total / ppl
    if not (liters and ppl and total) or liters <= 0 or ppl <= 0 or total <= 0:
        raise ValueError("Give at least two of: litres, price per litre, total price")
    return R(liters, 3), R(ppl, 4), R(total, 2)


def row_values(expenses_conn, d: str, odometer: float, liters, ppl, total, currency: str, full_tank: bool,
               notes: str | None, rate: float | None = None, level_after: float | None = None,
               book: fx.RateBook | None = None) -> dict:
    liters, ppl, total = complete_amounts(liters, ppl, total)
    if full_tank or level_after is None or not 0 < level_after < 1:
        level_after = None
    # Exchange rates live in the main database; any supported currency stores
    # the canonical CHF/EUR amounts alongside the original amount.
    chf_eur, chf, eur = fx.canonical_amounts(
        expenses_conn, total, currency, d, chf_eur_rate=rate, book=book,
    )
    if chf is None or eur is None:
        chf_eur = chf = eur = None
    return {"date": d, "odometer": odometer, "liters": liters, "price_per_liter": ppl, "total_price": total,
            "currency": currency, "full_tank": int(full_tank), "fx_chf_eur": chf_eur,
            "total_chf": chf, "total_eur": eur,
            "notes": (notes or "").strip() or None, "level_after": level_after}


# ------------------------------------------------------------------ metrics
def compute(conn: Connection, ccy: str = "CHF", expenses_conn: Connection | None = None) -> dict:
    ccy = currencies.normalise(ccy) or "CHF"
    rows = [dict(r) for r in conn.execute("SELECT * FROM fillups ORDER BY odometer, date, id")]
    unavailable = fxmeta.Unavailable()
    book = None
    if ccy not in ("CHF", "EUR"):
        if expenses_conn is None:
            raise ValueError("A main-database connection is required for non-canonical fuel currencies")
        book = fx.rate_book(expenses_conn)
        if rows:
            book.prefetch(date.fromisoformat(min(r["date"] for r in rows)),
                          date.fromisoformat(max(r["date"] for r in rows)), {ccy})
    for r in rows:
        # Identity conversion is always the original amount; canonical targets
        # use the stored value; other targets need the CHF->target rate.  A
        # missing rate leaves ``value`` NULL and must never become 1:1.
        value, missing = fxmeta.display_value(
            book, r["total_price"], r["currency"], r["date"], ccy,
            r["total_chf"], r["total_eur"])
        r["value"] = value
        if missing:
            fxmeta.flag_field(r, "value", missing)
            unavailable.add("fuel", r["id"], f"Fill-up {r['id']}",
                            r["total_price"], r["currency"], r["date"])
    tank = tank_size(conn)
    anchor = None             # last fill-up after which we know how full the tank was
    pending_l, pending_cost, pending_n = 0.0, 0.0, 0
    pending_cost_missing = False
    prev = None
    legs = []
    for r in rows:
        if r["value"] is None:
            r["ppl_display"] = None
            fxmeta.flag_field(r, "ppl_display", r.get("fx_missing"))
        else:
            r["ppl_display"] = R(r["value"] / r["liters"], 4)
        r["level"] = 1.0 if r["full_tank"] else r.get("level_after")  # None = partial, level not known
        r["warning"] = None
        if prev and r["odometer"] <= prev["odometer"]:
            r["warning"] = "Odometer not higher than the previous fill-up"
        if prev and r["date"] < prev["date"]:
            r["warning"] = "Date is earlier than the previous fill-up (by km)"
        if r["liters"] > tank * 1.05:
            r["warning"] = f"More litres than the tank holds ({tank:g} l): check the litres or the tank size"
        pending_l += r["liters"]
        if r["value"] is None:
            pending_cost_missing = True
        else:
            pending_cost += r["value"]
        pending_n += 1
        if r["level"] is not None:
            if anchor is not None:
                km = r["odometer"] - anchor["odometer"]
                used = pending_l + (anchor["level"] - r["level"]) * tank
                estimated = anchor["level"] < 1 or r["level"] < 1
                if km > 0 and used > 0:
                    # Full at both ends: what you paid to fill up. Otherwise: litres used x the price you paid.
                    # A missing fill-up price makes the whole stretch cost unavailable.
                    cost = None if pending_cost_missing else (
                        used * pending_cost / pending_l if estimated else pending_cost)
                    leg = {
                        "from_date": anchor["date"], "to_date": r["date"], "from_km": anchor["odometer"], "to_km": r["odometer"],
                        "date": r["date"], "km": km, "liters": used, "cost": cost, "estimated": estimated, "fills": pending_n,
                        "km_per_l": R(km / used), "l_per_100km": R(100 * used / km),
                        "cost_per_km": R(cost / km, 4) if cost is not None else None,
                    }
                    if cost is None:
                        missing = next((x.get("fx_missing") for x in rows
                                        if anchor["date"] <= x["date"] <= r["date"] and x.get("fx_missing")), None)
                        fxmeta.flag_field(leg, "cost", missing)
                        fxmeta.flag_field(leg, "cost_per_km", missing)
                    legs.append(leg)
            anchor = r
            pending_l, pending_cost, pending_n = 0.0, 0.0, 0
            pending_cost_missing = False
        prev = r

    summary = {}
    cost_legs = [x for x in legs if x["cost"] is not None]
    if legs:
        km = sum(x["km"] for x in legs)
        liters = sum(x["liters"] for x in legs)
        cons = [100 * x["liters"] / x["km"] for x in legs]
        summary = {
            "km": R(km, 0), "liters": R(liters, 1),
            "km_per_l": R(km / liters), "l_per_100km": R(100 * liters / km),
            "best_l_per_100km": R(min(cons)), "worst_l_per_100km": R(max(cons)),
            "median_l_per_100km": R(statistics.median(cons)),
        }
        if cost_legs:
            cost = sum(x["cost"] for x in cost_legs)
            cost_km = sum(x["km"] for x in cost_legs)
            summary["cost"] = R(cost)
            summary["cost_per_km"] = R(cost / cost_km, 4) if cost_km else None
        elif any(x["cost"] is None for x in legs):
            summary["cost"] = None
            summary["cost_unavailable"] = True
            summary["cost_per_km"] = None
            summary["cost_per_km_unavailable"] = True
    if rows:
        values = [r["value"] for r in rows if r["value"] is not None]
        total_value = sum(values) if values else None
        total_l = sum(r["liters"] for r in rows)
        # The average price is a converted-value metric: use only the litres
        # whose price could actually be converted.  ``total_liters`` remains
        # the original, FX-independent quantity.
        priced_l = sum(r["liters"] for r in rows if r["value"] is not None)
        summary.update({
            "fillups": len(rows), "first_date": min(r["date"] for r in rows), "last_date": max(r["date"] for r in rows),
            "odometer": rows[-1]["odometer"],
            "total_spent": R(total_value) if total_value is not None else None,
            "total_liters": R(total_l, 1),
            "avg_price_per_liter": R(total_value / priced_l, 4)
            if total_value is not None and priced_l else None,
        })
        if total_value is None:
            fxmeta.flag_field(summary, "total_spent",
                              next((r.get("fx_missing") for r in rows if r.get("fx_missing")), None))
            fxmeta.flag_field(summary, "avg_price_per_liter", summary.get("fx_missing"))

    # Per month: money spent, litres bought and km driven (each leg counted in the month it ends).
    months: dict[str, dict] = defaultdict(
        lambda: {"spent": 0.0, "liters": 0.0, "km": 0.0, "available": 0, "missing": None})
    for r in rows:
        entry = months[r["date"][:7]]
        if r["value"] is None:
            entry["missing"] = entry["missing"] or r.get("fx_missing")
        else:
            entry["spent"] += r["value"]
            entry["available"] += 1
        entry["liters"] += r["liters"]
    for x in legs:
        months[x["date"][:7]]["km"] += x["km"]
    monthly = []
    for m, v in sorted(months.items()):
        row = {"month": m, "spent": R(v["spent"]) if v["available"] else None,
               "liters": R(v["liters"], 1), "km": R(v["km"], 0)}
        if not v["available"]:
            fxmeta.flag_field(row, "spent", v["missing"])
        elif v["missing"]:
            row["incomplete"] = True
            fxmeta.flag_row(row, v["missing"])
        monthly.append(row)

    # The last 12 months on their own, for a quick "lately" view.
    year_ago = date(today().year - 1, today().month, 1).isoformat()
    recent = [x for x in legs if x["date"] >= year_ago]
    if recent:
        km = sum(x["km"] for x in recent)
        summary["last12_l_per_100km"] = R(100 * sum(x["liters"] for x in recent) / km)
        recent_cost = [x for x in recent if x["cost"] is not None]
        if recent_cost:
            recent_km = sum(x["km"] for x in recent_cost)
            summary["last12_cost_per_km"] = R(sum(x["cost"] for x in recent_cost) / recent_km, 4)
        elif any(x["cost"] is None for x in recent):
            summary["last12_cost_per_km"] = None
            summary["last12_cost_per_km_unavailable"] = True
        summary["last12_km"] = R(km, 0)

    # The stretch since the latest fill-up: measured at the next one. With the tank level we can estimate the range.
    current = None
    if rows:
        last = rows[-1]
        rate = summary.get("last12_l_per_100km") or summary.get("l_per_100km")
        in_tank = last["level"] * tank if last["level"] is not None else None
        current = {"from_date": last["date"], "from_km": last["odometer"], "level": last["level"],
                   "liters_in_tank": R(in_tank, 1) if in_tank is not None else None,
                   "range_km": R(in_tank / rate * 100, 0) if in_tank and rate else None}
    if summary.get("l_per_100km"):
        summary["full_tank_range_km"] = R(tank / summary.get("last12_l_per_100km", summary["l_per_100km"]) * 100, 0)

    out_legs = [{**x, "km": R(x["km"], 1), "liters": R(x["liters"], 2),
                 "cost": R(x["cost"]) if x["cost"] is not None else None} for x in reversed(legs)]
    return {"ccy": ccy, "tank_liters": tank, "fillups": list(reversed(rows)), "legs": out_legs, "current": current,
            "summary": summary, "monthly": monthly, "fx_unavailable": unavailable.summary()}


# ------------------------------------------------------------------ import / export
_DATE = re.compile(r"^\s*(\d{1,4})[-/.](\d{1,2})[-/.](\d{1,4})")


def _candidates(text: str) -> list[date]:
    """Possible dates for a cell: ISO, day-first, then month-first."""
    m = _DATE.match(text or "")
    if not m:
        return []
    a, b, c = m.groups()
    out = []
    try_ = [(int(a), int(b), int(c))] if len(a) == 4 else [(int(c), int(b), int(a)), (int(c), int(a), int(b))]
    for y, mo, d in try_:
        try:
            out.append(date(y, mo, d))
        except ValueError:
            pass
    return out


HEADERS = {
    "date": "date", "fuel amount": "liters", "liters": "liters", "litres": "liters", "liter": "liters",
    "total price": "total", "total": "total", "price per liter": "ppl", "price per litre": "ppl", "price_per_liter": "ppl",
    "km": "km", "odometer": "km", "type": "type", "currency": "currency", "full tank": "full", "full_tank": "full",
    "notes": "notes", "tank level": "level", "tank after": "level", "level after": "level",
    # Canonical columns written by this app's export: informational, recomputed
    # from the original amount/currency so an edited import stays consistent.
    "chf price": "chf_price", "eur price": "eur_price",
    # Informational unavailable marker; conversion is recomputed on import.
    "fx status": "fx_status",
}


def import_csv(conn: Connection, expenses_conn: Connection, data: bytes,
               mode: str = "append", dry_run: bool = True) -> dict:
    """Import the sheet's Gas tab (File > Download > CSV) or this app's fuel export."""
    text = data.decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    rep = {"rows_read": 0, "imported": 0, "skipped_duplicates": 0, "errors": [], "warnings": [], "dry_run": dry_run, "mode": mode}
    try:
        header = next(reader)
    except StopIteration:
        rep["errors"].append("The file is empty.")
        return rep
    cols: dict[str, int] = {}
    for i, h in enumerate(header):
        k = HEADERS.get(h.strip().lower())
        if k and k not in cols:
            cols[k] = i
    missing = [c for c in ("date", "km") if c not in cols]
    if missing or not ({"liters", "total", "ppl"} & set(cols)):
        rep["errors"].append(f"Missing columns. Need Date, Km and two of Fuel amount / Price per liter / Total price. Found: {', '.join(header)}")
        return rep

    def get(row, k):
        i = cols.get(k)
        return row[i].strip() if i is not None and i < len(row) else ""

    currency_config = currencies.get_config(expenses_conn)
    parsed = []
    for line_no, row in enumerate(reader, start=2):
        if not any(c.strip() for c in row):
            continue
        rep["rows_read"] += 1
        km = parse_number(get(row, "km"))
        cands = _candidates(get(row, "date"))
        if km is None or not cands:
            rep["errors"].append(f"Line {line_no}: needs a date and the km")
            continue
        try:
            liters, ppl, total = complete_amounts(parse_number(get(row, "liters")), parse_number(get(row, "ppl")),
                                                  parse_number(get(row, "total")))
        except ValueError as e:
            rep["errors"].append(f"Line {line_no}: {e}")
            continue
        ccy = currencies.normalise(get(row, "currency") or get(row, "type")) or currency_config["primary"]
        if not currencies.is_supported(ccy):
            rep["errors"].append(f"Line {line_no}: currency '{ccy}' is not supported")
            continue
        if ccy not in currency_config["enabled"]:
            rep["errors"].append(f"Line {line_no}: currency '{ccy}' is not enabled")
            continue
        full_txt = get(row, "full")
        parsed.append({"line": line_no, "km": km, "cands": cands, "liters": liters, "ppl": ppl, "total": total,
                       "currency": ccy, "full": parse_bool(full_txt) if full_txt else None,
                       "notes": get(row, "notes"), "level": parse_number(get(row, "level"))})

    parsed.sort(key=lambda p: p["km"])
    # Dates: day-first unless that is impossible or clearly out of order while month-first fits (phone-typed US dates).
    for i, p in enumerate(parsed):
        prev_d = parsed[i - 1]["date"] if i else None
        nxt = parsed[i + 1]["cands"][0] if i + 1 < len(parsed) else None
        choice = p["cands"][0]
        if len(p["cands"]) > 1:
            fits = lambda d: (prev_d is None or d >= prev_d) and (nxt is None or d <= nxt)  # noqa: E731
            if not fits(choice) and fits(p["cands"][1]):
                choice = p["cands"][1]
                rep["warnings"].append(f"Line {p['line']}: date read as {choice.isoformat()} (month first) to match the km order")
        p["date"] = choice
        if prev_d and choice < prev_d:
            rep["warnings"].append(f"Line {p['line']}: date {choice.isoformat()} is before the previous fill-up by km; check it")

    # Partial fills: a small fill followed by a very short drive (e.g. 8.7 l then 42 km later a full tank).
    if len(parsed) >= 4:
        med_l = statistics.median(p["liters"] for p in parsed)
        gaps = [b["km"] - a["km"] for a, b in zip(parsed, parsed[1:])]
        med_gap = statistics.median(gaps)
        for i, p in enumerate(parsed):
            if p["full"] is None:
                short_next = i + 1 < len(parsed) and gaps[i] < 0.15 * med_gap
                p["full"] = not (short_next and p["liters"] < 0.5 * med_l)
                if not p["full"]:
                    rep["warnings"].append(f"Line {p['line']}: {p['liters']} l on {p['date'].isoformat()} looks like a partial fill (marked as not full)")
    for p in parsed:
        if p["full"] is None:
            p["full"] = True

    book = fx.rate_book(expenses_conn, allow_network=not dry_run)
    if parsed and not dry_run:  # one request per currency for all exchange rates instead of one per row
        book.prefetch(min(p["date"] for p in parsed), max(p["date"] for p in parsed),
                      {p["currency"] for p in parsed} | {"CHF", "EUR"})
        expenses_conn.commit()
        book.allow_network = False  # every later lookup is in-memory/stored
    conn.execute("SAVEPOINT gas_import")
    try:
        if mode == "replace":
            conn.execute("DELETE FROM fillups")
        existing = {(r[0], round(r[1], 1)) for r in conn.execute("SELECT date, odometer FROM fillups")}
        for p in parsed:
            key = (p["date"].isoformat(), round(p["km"], 1))
            if key in existing:
                rep["skipped_duplicates"] += 1
                continue
            existing.add(key)
            lvl = p.get("level")
            lvl = lvl / 100 if lvl and lvl > 1 else lvl  # 75 or 0.75
            v = row_values(expenses_conn, p["date"].isoformat(), p["km"], p["liters"], p["ppl"], p["total"],
                           p["currency"], p["full"], p["notes"], level_after=lvl, book=book)
            conn.execute(f"INSERT INTO fillups({','.join(v)}) VALUES ({','.join('?' * len(v))})", list(v.values()))
            rep["imported"] += 1
            if v["total_chf"] is None or v["total_eur"] is None:
                day = p["date"].isoformat()
                rep["warnings"].append(
                    f"Line {p['line']} (fill-up {day}): exchange rate unavailable for "
                    f"{p['currency']} on {day}; imported with original amount, conversion pending"
                )
        if dry_run:
            conn.execute("ROLLBACK TO gas_import")
        else:
            touch(conn)
        conn.execute("RELEASE gas_import")
        if not dry_run:
            conn.commit()
    except Exception:
        conn.execute("ROLLBACK TO gas_import")
        conn.execute("RELEASE gas_import")
        raise
    return rep


def export_csv(conn: Connection) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Date", "Km", "Fuel amount", "Price per liter", "Total price", "Currency", "Full tank",
                "Tank level", "Notes", "CHF price", "EUR price", "FX Status"])
    for r in conn.execute("SELECT * FROM fillups ORDER BY odometer"):
        unavailable = r["total_chf"] is None or r["total_eur"] is None
        w.writerow([r["date"], f"{r['odometer']:g}", f"{r['liters']:.2f}", f"{r['price_per_liter']:.3f}",
                    f"{r['total_price']:.2f}", r["currency"], "TRUE" if r["full_tank"] else "FALSE",
                    f"{r['level_after']:g}" if r["level_after"] is not None else "", r["notes"] or "",
                    f"{r['total_chf']:.2f}" if r["total_chf"] is not None else "",
                    f"{r['total_eur']:.2f}" if r["total_eur"] is not None else "",
                    "unavailable" if unavailable else "ok"])
    return out.getvalue()
