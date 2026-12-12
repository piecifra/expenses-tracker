"""Operator CLI: ``python -m app.migrate status|upgrade|backup|check``.

The same code path is used by application startup and by tests, so an operator
can inspect or rehearse an upgrade without starting the web server.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import gas
from .config import get_settings
from .db import (
    FUEL_LEGACY_V1,
    MAIN_LEGACY_V1,
    check_readiness,
    connect,
    connect_fuel,
    create_verified_backup,
    effective_main_migrations,
    get_database,
    get_fuel_database,
    migrate,
    migration_status,
    redact_url,
)


def _status_for(name: str, database, migrations, legacy_v1=None) -> dict:
    path = getattr(database, "path", None)
    if path and path != ":memory:" and not Path(path).exists():
        return {"database": name, "url": redact_url(database.url), "exists": False}
    conn = database.connect()
    try:
        status = migration_status(conn, migrations, legacy_v1=legacy_v1)
    finally:
        conn.close()
    return {"database": name, "url": redact_url(database.url), "exists": True, **status}


def _print_status() -> int:
    settings = get_settings()
    main_db = get_database()
    fuel_db = get_fuel_database()
    main = _status_for(
        "expenses", main_db, effective_main_migrations(main_db), MAIN_LEGACY_V1
    )
    fuel = _status_for(
        "gas", fuel_db, gas.effective_fuel_migrations(fuel_db), FUEL_LEGACY_V1
    )
    print(f"Main: {redact_url(settings.database_url)}")
    print(json.dumps(main, indent=2, default=str))
    print(f"Fuel: {redact_url(settings.fuel_database_url)}")
    print(json.dumps(fuel, indent=2, default=str))
    ok = all(x.get("exists") and x.get("complete") for x in (main, fuel))
    return 0 if ok else 1


def _upgrade() -> int:
    conn = connect()
    try:
        result = migrate(conn)
        print(f"main: {result}")
    finally:
        conn.close()
    conn = connect_fuel()
    try:
        result = gas.migrate(conn)
        print(f"fuel: {result}")
    finally:
        conn.close()
    return 0


def _backup() -> int:
    settings = get_settings()
    main_db = get_database()
    fuel_db = get_fuel_database()
    for name, database, migrations, legacy_v1 in (
        ("expenses", main_db, effective_main_migrations(main_db), MAIN_LEGACY_V1),
        ("gas", fuel_db, gas.effective_fuel_migrations(fuel_db), FUEL_LEGACY_V1),
    ):
        path = getattr(database, "path", None)
        if path and path != ":memory:" and not Path(path).exists():
            print(f"{name}: database does not exist; run `python -m app.migrate upgrade` first")
            return 1
        conn = database.connect()
        try:
            status = migration_status(conn, migrations, legacy_v1=legacy_v1)
            path = create_verified_backup(
                conn, settings.backup_dir, name, max(status["current_version"], 1)
            )
            print(f"{name}: verified backup {path}")
        finally:
            conn.close()
    return 0


def _check() -> int:
    result = check_readiness()
    print(json.dumps(result, indent=2, default=str))
    return 0 if result["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.migrate", description=__doc__)
    parser.add_argument("command", choices=["status", "upgrade", "backup", "check"])
    args = parser.parse_args(argv)
    if args.command == "status":
        return _print_status()
    if args.command == "upgrade":
        return _upgrade()
    if args.command == "backup":
        return _backup()
    return _check()


if __name__ == "__main__":
    sys.exit(main())