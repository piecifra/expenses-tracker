"""Audit trail for expense changes.

Snapshots are JSON objects of the complete ``expenses`` row.  They deliberately
include ``client_id``, timestamps and ``deleted_at`` so the history explains
exactly what happened and delete/restore can be checked for data fidelity.
"""
from __future__ import annotations

import json
from typing import Any

from .db import Connection, now_iso

ENTITY_EXPENSE = "expense"
EXPENSE_SEQUENCE = "expenses"


def next_expense_id(conn: Connection) -> int:
    """Allocate an id that is never reused, even after permanent deletion.

    SQLite's plain ``INTEGER PRIMARY KEY`` would otherwise reuse ``MAX(id)+1``
    and attach a new expense to an old audit trail.  The high-water row is
    advanced in the caller's transaction; the ``MAX`` guard also covers explicit
    ids from imports of older data and dbcopy.
    """
    max_expense = int(conn.scalar("SELECT COALESCE(MAX(id), 0) FROM expenses") or 0)
    max_audit = int(conn.scalar(
        "SELECT COALESCE(MAX(entity_id), 0) FROM audit_log WHERE entity_type = ?",
        (ENTITY_EXPENSE,),
    ) or 0)
    high = max(max_expense, max_audit)
    conn.execute(
        conn.dialect.upsert(
            "expense_id_seq", ["name", "next_id"], ["name"], ignore=True
        ),
        (EXPENSE_SEQUENCE, high + 1),
    )
    conn.execute(
        "UPDATE expense_id_seq SET next_id = CASE WHEN next_id <= ? THEN ? ELSE next_id END "
        "WHERE name = ?",
        (high, high + 1, EXPENSE_SEQUENCE),
    )
    conn.execute(
        "UPDATE expense_id_seq SET next_id = next_id + 1 WHERE name = ?",
        (EXPENSE_SEQUENCE,),
    )
    new_id = int(conn.scalar(
        "SELECT next_id - 1 FROM expense_id_seq WHERE name = ?", (EXPENSE_SEQUENCE,)
    ))
    if conn.dialect.name == "postgresql":
        # The id is inserted explicitly, so the identity sequence must follow
        # it; otherwise the next implicit insert would collide with this one.
        # setval() is not transactional, but a gap is harmless: ids must never
        # be reused, and expense_id_seq remains the source of truth.
        sequence = conn.scalar("SELECT pg_get_serial_sequence(?, 'id')", ("expenses",))
        if sequence:
            conn.execute("SELECT setval(?, ?, true)", (sequence, new_id))
    return new_id


def _json(row: dict[str, Any] | None) -> str | None:
    if row is None:
        return None
    return json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def expense_snapshot(conn: Connection, expense_id: int) -> dict | None:
    """Full stored row, including trashed rows (the audit trail must see them)."""
    row = conn.execute("SELECT * FROM expenses WHERE id = ?", (expense_id,)).fetchone()
    return dict(row) if row is not None else None


def record(conn: Connection, entity_type: str, entity_id: int, action: str,
           old: dict | None, new: dict | None) -> None:
    conn.execute(
        "INSERT INTO audit_log(entity_type, entity_id, action, old_json, new_json, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (entity_type, entity_id, action, _json(old), _json(new), now_iso()),
    )


def record_expense(conn: Connection, action: str, old: dict | None, new: dict | None) -> None:
    row = new or old
    if row is None:
        return
    record(conn, ENTITY_EXPENSE, int(row["id"]), action, old, new)


def expense_history(conn: Connection, expense_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, action, old_json, new_json, created_at FROM audit_log "
        "WHERE entity_type = ? AND entity_id = ? ORDER BY id",
        (ENTITY_EXPENSE, expense_id),
    ).fetchall()
    out = []
    for row in rows:
        out.append({
            "id": row["id"],
            "action": row["action"],
            "old": json.loads(row["old_json"]) if row["old_json"] else None,
            "new": json.loads(row["new_json"]) if row["new_json"] else None,
            "created_at": row["created_at"],
        })
    return out
