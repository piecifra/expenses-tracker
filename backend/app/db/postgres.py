"""PostgreSQL backend built on psycopg 3.

The application keeps its SQLite representations on purpose: dates and
timestamps are ISO ``TEXT``, booleans are ``INTEGER`` 0/1 and amounts are
``DOUBLE PRECISION``.  Connections are short lived (one per request/job) and
libpq reads TLS settings (``sslmode`` and friends) from the connection URL or
the usual ``PG*`` environment variables.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

from .api import (
    BackupError,
    Connection,
    Cursor,
    Database,
    DBError,
    IntegrityError,
    OperationalError,
)
from .dialect import POSTGRESQL, PostgreSQLDialect
from .urls import redact_text, redact_url


def _translate(exc: BaseException, url: str = "") -> DBError:
    message = redact_text(str(exc), url) if url else str(exc)
    name = type(exc).__name__.lower()
    if "integrity" in name or "unique" in name or "foreignkey" in name or "check" in name:
        return IntegrityError(message)
    if "operational" in name or "connection" in name:
        return OperationalError(message)
    return DBError(message)


def _escape_percent(sql: str) -> str:
    """Escape literal ``%`` for psycopg's placeholder parser."""
    out = []
    i = 0
    while i < len(sql):
        if sql[i] == "%":
            if i + 1 < len(sql) and sql[i + 1] in ("s", "b", "t"):
                out.append(sql[i:i + 2])
                i += 2
                continue
            out.append("%%")
        else:
            out.append(sql[i])
        i += 1
    return "".join(out)


def _params(sql: str, params: Sequence[Any] | Mapping[str, Any] | None):
    """Translate qmark placeholders and return psycopg-friendly arguments."""
    if isinstance(params, Mapping):
        # Named placeholders are rare in the app; support them explicitly.
        out = []
        for key, value in params.items():
            out.append(key)
        return sql, params
    values = tuple(params or ())
    if not values:
        return sql, None
    return sql, values


def pg_environment(url: str) -> dict[str, str]:
    """Build libpq environment for pg_dump without putting secrets in argv."""
    env = dict(os.environ)
    try:
        from psycopg.conninfo import conninfo_to_dict

        info = conninfo_to_dict(url)
    except Exception:
        info = {}
    mapping = {
        "host": "PGHOST",
        "hostaddr": "PGHOSTADDR",
        "port": "PGPORT",
        "user": "PGUSER",
        "password": "PGPASSWORD",
        "dbname": "PGDATABASE",
        "sslmode": "PGSSLMODE",
        "sslcert": "PGSSLCERT",
        "sslkey": "PGSSLKEY",
        "sslrootcert": "PGSSLROOTCERT",
        "sslcrl": "PGSSLCRL",
        "service": "PGSERVICE",
        "connect_timeout": "PGCONNECT_TIMEOUT",
        "options": "PGOPTIONS",
        "application_name": "PGAPPNAME",
    }
    for key, env_name in mapping.items():
        value = info.get(key)
        if value not in (None, ""):
            env[env_name] = str(value)
    return env


class PostgreSQLConnection(Connection):
    dialect: PostgreSQLDialect = POSTGRESQL

    def __init__(self, raw, database: "PostgreSQLDatabase"):
        self._raw = raw
        self._database = database
        self._tx_depth = 0

    @property
    def raw(self):
        return self._raw

    def _execute(self, sql: str, params=()):
        sql = self.dialect.translate_placeholders(sql)
        sql, values = _params(sql, params)
        try:
            if values is None:
                return self._raw.execute(sql, prepare=False)
            return self._raw.execute(_escape_percent(sql), values, prepare=False)
        except Exception as exc:
            raise _translate(exc, getattr(self._database, "url", "")) from exc

    def execute(self, sql: str, params: Sequence[Any] | Mapping[str, Any] = ()) -> Cursor:
        return Cursor(self._execute(sql, params), self)

    def executemany(self, sql: str, seq_of_params: Iterable[Sequence[Any] | Mapping[str, Any]]) -> Cursor:
        sql = self.dialect.translate_placeholders(sql)
        values = [tuple(p) if not isinstance(p, Mapping) else p for p in seq_of_params]
        if values and isinstance(values[0], Mapping):
            raise DBError("mapping parameters are not supported by executemany")
        try:
            cur = self._raw.cursor()
            cur.executemany(_escape_percent(sql), values)
            return Cursor(cur, self)
        except Exception as exc:
            raise _translate(exc, getattr(self._database, "url", "")) from exc

    def executescript(self, sql: str) -> None:
        # Match sqlite3.executescript: finish any open transaction first.
        try:
            if self.in_transaction:
                self._raw.commit()
            self._raw.execute(sql, prepare=False)
            # Scripts used outside the migration runner may not carry their
            # own COMMIT; sqlite3 would commit them implicitly.
            if self.in_transaction:
                self._raw.commit()
        except Exception as exc:
            raise _translate(exc, getattr(self._database, "url", "")) from exc

    def commit(self) -> None:
        try:
            self._raw.commit()
        except Exception as exc:
            raise _translate(exc, getattr(self._database, "url", "")) from exc

    def rollback(self) -> None:
        try:
            self._raw.rollback()
        except Exception as exc:
            raise _translate(exc, getattr(self._database, "url", "")) from exc

    def close(self) -> None:
        self._raw.close()

    @property
    def in_transaction(self) -> bool:
        try:
            from psycopg.pq import TransactionStatus

            return self._raw.info.transaction_status != TransactionStatus.IDLE
        except Exception:
            return bool(getattr(self._raw, "info", None))

    def insert(self, table: str, values: Mapping[str, Any] | Sequence[Any],
               columns: Sequence[str] | None = None) -> int:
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
        sql = (
            f"INSERT INTO {self.dialect.quote_ident(table)} ({names}) VALUES ({marks}) "
            "RETURNING id"
        )
        row = self._execute(sql, params).fetchone()
        if row is None:
            raise DBError(f"INSERT INTO {table} did not return an id")
        return int(row[0])

    def backup(self, destination) -> None:
        """Write a verified-format custom-format ``pg_dump`` to ``destination``."""
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        env = pg_environment(self._database.url)
        try:
            result = subprocess.run(
                ["pg_dump", "--format=custom", "--no-password", "--file", str(path)],
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise BackupError(f"pg_dump failed for {self._database.name}: {exc}") from exc
        if result.returncode != 0:
            try:
                path.unlink()
            except OSError:
                pass
            detail = (result.stderr or "").strip().splitlines()
            safe = detail[-1] if detail else f"exit status {result.returncode}"
            raise BackupError(f"pg_dump failed for {self._database.name}: {safe}")


class PostgreSQLDatabase(Database):
    def __init__(self, url: str, *, timeout: float = 10):
        self.url = url
        self.timeout = float(timeout)
        self.dialect = POSTGRESQL

    @property
    def name(self) -> str:
        try:
            path = urlsplit(self.url).path.rsplit("/", 1)[-1]
            return path or "postgres"
        except ValueError:
            return "postgres"

    def connect(self) -> PostgreSQLConnection:
        try:
            import psycopg

            raw = psycopg.connect(
                self.url,
                connect_timeout=max(1, int(self.timeout)),
                autocommit=False,
            )
        except Exception as exc:
            raise _translate(exc, self.url) from exc
        return PostgreSQLConnection(raw, self)

    def __repr__(self) -> str:
        return f"PostgreSQLDatabase({redact_url(self.url)!r})"