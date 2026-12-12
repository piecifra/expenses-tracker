"""Small DB-API abstraction used by the whole application.

The app deliberately does not use an ORM: it has a few hundred hand-written SQL
statements and a thin wrapper keeps them readable while hiding the differences
between SQLite and a future server database.

A :class:`Connection` is short lived (one per request/job).  Rows are wrapped so
existing code can use either ``row["column"]`` or ``row[0]``.  ``insert()``
returns the new integer id and ``transaction()`` gives an explicit transaction
boundary.
"""
from __future__ import annotations

import abc
from contextlib import contextmanager
from typing import Any, Iterable, Iterator, Mapping, Sequence


class DBError(Exception):
    """Base class for database errors raised through the abstraction."""


class IntegrityError(DBError):
    """A uniqueness/foreign-key/check constraint was violated."""


class OperationalError(DBError):
    """The database could not execute a statement."""


class MigrationError(DBError):
    """A schema migration could not be completed safely."""


class SchemaTooNewError(MigrationError):
    """The database was written by a newer version of the application."""


class BackupError(MigrationError):
    """A pre-migration backup could not be created or verified."""


class Row:
    """A result row supporting both mapping (``row["name"]``) and index access.

    ``dict(row)`` works because the object exposes ``keys()``; iteration yields
    values only, so ``dict(list_of_two_column_rows)`` keeps working as it did
    with ``sqlite3.Row``.
    """

    __slots__ = ("_values", "_keys", "_index")

    def __init__(self, values: Sequence[Any], keys: Sequence[str]):
        self._values = tuple(values)
        self._keys = tuple(keys)
        index: dict[str, int] = {}
        for i, key in enumerate(self._keys):
            index.setdefault(key, i)
            index.setdefault(key.lower(), i)
        self._index = index

    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return self._values[key]
        try:
            return self._values[self._index[key]]
        except KeyError:
            try:
                return self._values[self._index[key.lower()]]
            except (KeyError, AttributeError):
                raise KeyError(key) from None

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return f"Row({dict(zip(self._keys, self._values))!r})"

    def __eq__(self, other) -> bool:
        if isinstance(other, Row):
            return self._values == other._values
        if isinstance(other, (tuple, list)):
            return self._values == tuple(other)
        return NotImplemented

    def keys(self) -> list[str]:
        return list(self._keys)

    def get(self, key: str, default=None):
        try:
            return self[key]
        except KeyError:
            return default


class Cursor(Iterator[Row]):
    """Thin wrapper around a DB-API cursor returning :class:`Row` objects."""

    def __init__(self, raw, connection: "Connection"):
        self._raw = raw
        self._connection = connection
        self._keys: list[str] | None = None

    def _row(self, values):
        if values is None:
            return None
        if self._keys is None:
            self._keys = [d[0] for d in (self._raw.description or ())]
        return Row(values, self._keys)

    def fetchone(self) -> Row | None:
        return self._row(self._raw.fetchone())

    def fetchall(self) -> list[Row]:
        if self._keys is None:
            self._keys = [d[0] for d in (self._raw.description or ())]
        return [Row(values, self._keys) for values in self._raw.fetchall()]

    def fetchmany(self, size: int | None = None) -> list[Row]:
        rows = self._raw.fetchmany() if size is None else self._raw.fetchmany(size)
        if self._keys is None:
            self._keys = [d[0] for d in (self._raw.description or ())]
        return [Row(values, self._keys) for values in rows]

    @property
    def rowcount(self) -> int:
        return self._raw.rowcount

    @property
    def lastrowid(self):
        """Kept for backwards compatibility in tests; app code uses insert()."""
        return self._raw.lastrowid

    @property
    def description(self):
        return self._raw.description

    def close(self) -> None:
        self._raw.close()

    def __iter__(self) -> "Cursor":
        return self

    def __next__(self) -> Row:
        row = self.fetchone()
        if row is None:
            raise StopIteration
        return row


class Connection(abc.ABC):
    """A single database connection."""

    dialect: "Any"

    @abc.abstractmethod
    def execute(self, sql: str, params: Sequence[Any] | Mapping[str, Any] = ()) -> Cursor:
        ...

    @abc.abstractmethod
    def executemany(self, sql: str, seq_of_params: Iterable[Sequence[Any] | Mapping[str, Any]]) -> Cursor:
        ...

    @abc.abstractmethod
    def executescript(self, sql: str) -> None:
        """Execute a multi-statement script (migrations only)."""

    @abc.abstractmethod
    def commit(self) -> None:
        ...

    @abc.abstractmethod
    def rollback(self) -> None:
        ...

    @abc.abstractmethod
    def close(self) -> None:
        ...

    @property
    @abc.abstractmethod
    def in_transaction(self) -> bool:
        ...

    @abc.abstractmethod
    def backup(self, destination) -> None:
        """Write a consistent copy of this database to ``destination``."""

    # ---------------------------------------------------------------- helpers
    def insert(self, table: str, values: Mapping[str, Any] | Sequence[Any],
               columns: Sequence[str] | None = None) -> int:
        """Insert one row and return its integer id.

        ``values`` may be a mapping (column -> value) or a sequence together
        with an explicit ``columns`` list.  Server backends override this with
        ``INSERT ... RETURNING id``.
        """
        if isinstance(values, Mapping):
            cols = list(values.keys())
            params = list(values.values())
        else:
            if columns is None:
                raise ValueError("columns are required when values is a sequence")
            cols = list(columns)
            params = list(values)
        if not cols:
            raise ValueError("insert needs at least one column")
        names = ", ".join(self.dialect.quote_ident(c) for c in cols)
        marks = self.dialect.placeholders(len(cols))
        cur = self.execute(
            f"INSERT INTO {self.dialect.quote_ident(table)} ({names}) VALUES ({marks})", params
        )
        return int(cur.lastrowid)

    def query(self, sql: str, params: Sequence[Any] | Mapping[str, Any] = ()) -> list[Row]:
        return self.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: Sequence[Any] | Mapping[str, Any] = ()) -> Row | None:
        return self.execute(sql, params).fetchone()

    def scalar(self, sql: str, params: Sequence[Any] | Mapping[str, Any] = ()) -> Any:
        row = self.execute(sql, params).fetchone()
        return row[0] if row is not None else None

    @contextmanager
    def transaction(self):
        """Explicit transaction; nested blocks use savepoints.

        The wrapper keeps sqlite3's normal implicit-transaction behaviour for
        backwards compatibility, so a block that follows earlier DML adopts
        that transaction and commits it on success.
        """
        if getattr(self, "_tx_depth", 0):
            self._tx_depth += 1
            name = f"app_tx_{self._tx_depth}"
            self.execute(f"SAVEPOINT {name}")
            try:
                yield self
            except BaseException:
                self.execute(f"ROLLBACK TO {name}")
                self.execute(f"RELEASE {name}")
                raise
            else:
                self.execute(f"RELEASE {name}")
            finally:
                self._tx_depth -= 1
            return

        if not self.in_transaction:
            self.execute("BEGIN")
        self._tx_depth = 1
        try:
            yield self
        except BaseException:
            self.rollback()
            raise
        else:
            self.commit()
        finally:
            self._tx_depth = 0

    def __enter__(self) -> "Connection":
        # Match sqlite3's connection context manager: commit/rollback only.
        # Closing stays an explicit responsibility of the caller/request scope.
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is None:
            self.commit()
        else:
            self.rollback()


class Database(abc.ABC):
    """A configured database (backend + location), able to open connections."""

    url: str
    dialect: Any

    @classmethod
    def from_url(cls, url: str, *, timeout: float = 10) -> "Database":
        from .sqlite import SQLiteDatabase

        scheme = url.split(":", 1)[0].lower() if ":" in url else ""
        if scheme == "sqlite":
            return SQLiteDatabase(url, timeout=timeout)
        if scheme in ("postgres", "postgresql"):
            from .postgres import PostgreSQLDatabase

            return PostgreSQLDatabase(url, timeout=timeout)
        raise ValueError(f"Unsupported DATABASE_URL scheme: {scheme or '(missing)'}")

    @abc.abstractmethod
    def connect(self) -> Connection:
        ...

    @property
    def name(self) -> str:
        return self.url.rsplit("/", 1)[-1] or "database"