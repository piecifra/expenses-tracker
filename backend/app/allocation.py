"""Spread each expense over the days it covers (same rule as the sheet's amortized tables).

start = covers_from, or the payment date when empty
days  = days, or 1 when empty
each covered day gets amount / days
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Iterable

from .db import Connection

MAX_DAYS = 3660  # ten years; protects against typos like 30000


def allocate(row) -> list[tuple[str, float | None, float | None]]:
    start = date.fromisoformat(row["covers_from"] or row["date"])
    n = max(1, min(int(row["days"] or 1), MAX_DAYS))
    if row["amount_chf"] is None or row["amount_eur"] is None:
        # The row stays visible in spread views; only its converted values are
        # unavailable.
        chf = eur = None
    else:
        chf = row["amount_chf"] / n
        eur = row["amount_eur"] / n
    return [((start + timedelta(days=i)).isoformat(), chf, eur) for i in range(n)]


def rebuild(conn: Connection, expense_ids: Iterable[int] | None = None) -> None:
    """Recompute daily_allocation for some expenses (or all when expense_ids is None). Caller commits."""
    if expense_ids is None:
        conn.execute("DELETE FROM daily_allocation")
        cur = conn.execute(
            "SELECT id, date, covers_from, days, amount_chf, amount_eur FROM expenses "
            "WHERE deleted_at IS NULL"
        )
    else:
        ids = list(expense_ids)
        if not ids:
            return
        marks = ",".join("?" * len(ids))
        conn.execute(f"DELETE FROM daily_allocation WHERE expense_id IN ({marks})", ids)
        cur = conn.execute(
            f"SELECT id, date, covers_from, days, amount_chf, amount_eur FROM expenses "
            f"WHERE id IN ({marks}) AND deleted_at IS NULL", ids
        )
    batch = []
    for r in cur.fetchall():
        for day, chf, eur in allocate(r):
            batch.append((r["id"], day, chf, eur))
    conn.executemany(
        "INSERT INTO daily_allocation(expense_id, day, amount_chf, amount_eur) VALUES (?,?,?,?)", batch
    )
