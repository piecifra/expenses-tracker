"""SQL dialect helpers.

Only the differences the application actually uses are modelled.  SQLite is the
implemented backend; the helpers are written so a PostgreSQL backend can reuse
them (placeholders, upserts, ``LOWER`` comparisons).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Sequence


def now_iso() -> str:
    """UTC timestamp in the exact format SQLite's ``strftime('%Y-%m-%dT%H:%M:%S','now')`` used."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def now_iso_ms() -> str:
    """UTC timestamp with milliseconds, matching ``strftime('%Y-%m-%dT%H:%M:%f','now')``."""
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}"


def qmark_to_format(sql: str) -> str:
    """Translate ``?`` placeholders to ``%s``, ignoring quoted strings/comments.

    A small scanner rather than a regex: a question mark inside a string literal
    (or an identifier/comment) must never be rewritten.
    """
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"', '`'):
            quote = ch
            j = i + 1
            while j < n:
                if sql[j] == quote:
                    if j + 1 < n and sql[j + 1] == quote:
                        j += 2
                        continue
                    break
                j += 1
            out.append(sql[i:j + 1])
            i = j + 1
            continue
        if ch == "[":  # SQL Server style identifier
            j = sql.find("]", i + 1)
            j = n - 1 if j < 0 else j
            out.append(sql[i:j + 1])
            i = j + 1
            continue
        if ch == "$":  # PostgreSQL dollar-quoted string: $$ ... $$ or $tag$ ... $tag$
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            if j < n and sql[j] == "$":
                delimiter = sql[i:j + 1]
                end = sql.find(delimiter, j + 1)
                end = n if end < 0 else end + len(delimiter)
                out.append(sql[i:end])
                i = end
                continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            j = sql.find("\n", i + 2)
            j = n if j < 0 else j
            out.append(sql[i:j])
            i = j
            continue
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            j = sql.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(sql[i:j])
            i = j
            continue
        if ch == "?":
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class Dialect:
    """Dialect operations.  The base class uses portable SQL where possible."""

    name = "sqlite"
    placeholder = "?"

    def placeholders(self, count: int) -> str:
        return ",".join([self.placeholder] * count)

    def quote_ident(self, name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    def lower(self, expression: str) -> str:
        return f"LOWER({expression})"

    def like(self, expression: str, placeholder: str | None = None) -> str:
        """Case-insensitive LIKE, preserving SQLite's default ASCII behaviour."""
        placeholder = placeholder or self.placeholder
        return f"LOWER({expression}) LIKE LOWER({placeholder})"

    def upsert(self, table: str, columns: Sequence[str], conflict_columns: Sequence[str],
               update_columns: Sequence[str] | None = None, *, ignore: bool = False) -> str:
        """Portable ``INSERT ... ON CONFLICT`` (works on SQLite >= 3.24 and PostgreSQL)."""
        names = ", ".join(self.quote_ident(c) for c in columns)
        marks = self.placeholders(len(columns))
        sql = f"INSERT INTO {self.quote_ident(table)} ({names}) VALUES ({marks})"
        if ignore:
            return sql + " ON CONFLICT DO NOTHING"
        updates = list(update_columns if update_columns is not None else columns)
        if not updates:
            return sql + " ON CONFLICT DO NOTHING"
        conflict = ", ".join(self.quote_ident(c) for c in conflict_columns)
        assignments = ", ".join(
            f"{self.quote_ident(c)} = excluded.{self.quote_ident(c)}" for c in updates
        )
        return f"{sql} ON CONFLICT ({conflict}) DO UPDATE SET {assignments}"

    def translate_placeholders(self, sql: str) -> str:
        return sql


class SQLiteDialect(Dialect):
    name = "sqlite"
    placeholder = "?"


class PostgreSQLDialect(Dialect):
    """Dialect metadata for the P0.2 backend (no driver dependency here)."""

    name = "postgresql"
    placeholder = "%s"

    def translate_placeholders(self, sql: str) -> str:
        return qmark_to_format(sql)


SQLITE = SQLiteDialect()
POSTGRESQL = PostgreSQLDialect()


def dialect_for(name: str) -> Dialect:
    if name == "sqlite":
        return SQLITE
    if name in ("postgres", "postgresql"):
        return POSTGRESQL
    raise ValueError(f"Unknown dialect {name!r}")


def insert_sql(table: str, columns: Iterable[str], conflict_columns: Iterable[str],
               update_columns: Iterable[str] | None = None, *, ignore: bool = False,
               dialect: Dialect = SQLITE) -> str:
    return dialect.upsert(table, list(columns), list(conflict_columns), update_columns, ignore=ignore)