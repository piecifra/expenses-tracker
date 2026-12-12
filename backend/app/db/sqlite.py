"""SQLite backend: connections, pragmas and online backups.

All SQLite-specific details (driver import, PRAGMAs, ``lastrowid``, online
backup) live here or in the migration module.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .api import (
    BackupError,
    Connection,
    Cursor,
    Database,
    DBError,
    IntegrityError,
    OperationalError,
)
from .dialect import SQLITE, SQLiteDialect
from .urls import sqlite_path_from_url


def _translate(exc: sqlite3.Error) -> DBError:
    if isinstance(exc, sqlite3.IntegrityError):
        return IntegrityError(str(exc))
    if isinstance(exc, sqlite3.OperationalError):
        return OperationalError(str(exc))
    return DBError(str(exc))


class SQLiteConnection(Connection):
    dialect: SQLiteDialect = SQLITE

    def __init__(self, raw: sqlite3.Connection, database: "SQLiteDatabase"):
        self._raw = raw
        self._database = database
        self._tx_depth = 0

    @property
    def raw(self) -> sqlite3.Connection:
        return self._raw

    def execute(self, sql: str, params: Sequence[Any] | Mapping[str, Any] = ()) -> Cursor:
        try:
            cur = self._raw.execute(sql, tuple(params) if not isinstance(params, Mapping) else params)
        except sqlite3.Error as exc:
            raise _translate(exc) from exc
        return Cursor(cur, self)

    def executemany(self, sql: str, seq_of_params: Iterable[Sequence[Any] | Mapping[str, Any]]) -> Cursor:
        try:
            cur = self._raw.executemany(sql, [tuple(p) if not isinstance(p, Mapping) else p for p in seq_of_params])
        except sqlite3.Error as exc:
            raise _translate(exc) from exc
        return Cursor(cur, self)

    def executescript(self, sql: str) -> None:
        try:
            self._raw.executescript(sql)
        except sqlite3.Error as exc:
            raise _translate(exc) from exc

    def commit(self) -> None:
        try:
            self._raw.commit()
        except sqlite3.Error as exc:
            raise _translate(exc) from exc

    def rollback(self) -> None:
        try:
            self._raw.rollback()
        except sqlite3.Error as exc:
            raise _translate(exc) from exc

    def close(self) -> None:
        self._raw.close()

    @property
    def in_transaction(self) -> bool:
        return bool(self._raw.in_transaction)

    def backup(self, destination) -> None:
        """Use SQLite's online backup API, safe while the app is running.

        An open write transaction on this same connection would make the
        backup call block, so it is committed first; the copy therefore holds
        exactly the caller's durable state.
        """
        if self._raw.in_transaction:
            self._raw.commit()
        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        out = sqlite3.connect(str(dest), timeout=30)
        try:
            with out:
                self._raw.backup(out)
        except sqlite3.Error as exc:
            raise BackupError(f"Could not back up database to {dest}: {exc}") from exc
        finally:
            out.close()


class SQLiteDatabase(Database):
    def __init__(self, url: str, *, timeout: float = 10):
        self.url = url
        self.path = sqlite_path_from_url(url)
        self.timeout = float(timeout)
        self.dialect = SQLITE
        self._memory_uri: str | None = None
        self._keeper: sqlite3.Connection | None = None
        if self.path == ":memory:":
            # Keep one shared in-memory database alive for the lifetime of this
            # Database object; every connection sees the same data.
            self._memory_uri = f"file:expenses-mem-{id(self):x}?mode=memory&cache=shared"
            self._keeper = sqlite3.connect(
                self._memory_uri, uri=True, timeout=self.timeout, check_same_thread=False
            )

    def connect(self) -> SQLiteConnection:
        try:
            if self._memory_uri is not None:
                raw = sqlite3.connect(
                    self._memory_uri, uri=True, timeout=self.timeout, check_same_thread=False
                )
            else:
                path = Path(self.path)
                if str(path) != ":memory:":
                    path.parent.mkdir(parents=True, exist_ok=True)
                raw = sqlite3.connect(str(path), timeout=self.timeout, check_same_thread=False)
            raw.execute("PRAGMA foreign_keys = ON")
            raw.execute(f"PRAGMA busy_timeout = {int(self.timeout * 1000)}")
            if self._memory_uri is None:
                raw.execute("PRAGMA journal_mode = WAL")
                raw.execute("PRAGMA synchronous = NORMAL")
        except sqlite3.Error as exc:
            raise _translate(exc) from exc
        return SQLiteConnection(raw, self)

    def __repr__(self) -> str:
        return f"SQLiteDatabase({self.url!r})"