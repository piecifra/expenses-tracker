import os
import sys
import tempfile
import uuid
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="expenses-test-")
def _pg_url(value: str) -> str:
    value = (value or "").strip()
    return value if value.split(":", 1)[0].lower() in ("postgres", "postgresql") else ""


TEST_DATABASE_URL = _pg_url(
    os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
)
TEST_FUEL_DATABASE_URL = _pg_url(
    os.environ.get("TEST_FUEL_DATABASE_URL")
    or os.environ.get("FUEL_DATABASE_URL", "")
) or TEST_DATABASE_URL
PG_MODE = bool(TEST_DATABASE_URL)
# Expose the resolved mode to test modules (DATABASE_URL-only runs included).
os.environ["EXPENSES_TEST_POSTGRESQL"] = "1" if PG_MODE else "0"
if PG_MODE:
    # Tests that explicitly open a SQLite path still exercise SQLite; the
    # shared `conn`, `client` and `fuel_conn` fixtures use isolated PostgreSQL
    # databases created from per-session migrated templates.  Do not export a
    # process-wide DATABASE_URL: tests that intentionally select SQLite with
    # DB_PATH/GAS_DB_PATH must keep doing so.
    for _var in ("DATABASE_URL", "FUEL_DATABASE_URL", "DB_PATH", "GAS_DB_PATH"):
        os.environ.pop(_var, None)
else:
    # The default suite is SQLite; do not let a developer/CI DATABASE_URL
    # redirect it to another DB.
    for _var in ("DATABASE_URL", "FUEL_DATABASE_URL", "DB_PATH", "GAS_DB_PATH"):
        os.environ.pop(_var, None)
os.environ.update({
    "DATA_DIR": _tmp,
    "APP_PASSWORD": "test-password",
    "FX_ENABLED": "0",
    "BACKGROUND_TASKS": "0",
    "TZ": "Europe/Zurich",
    "STATIC_DIR": str(Path(_tmp) / "static"),
})

FIXED_TODAY = date(2026, 10, 21)
FIXTURE = Path(__file__).parent / "fixtures" / "sept2026.csv"


def _database_url(base: str, name: str) -> str:
    parts = urlsplit(base)
    return urlunsplit((parts.scheme, parts.netloc, "/" + name, parts.query, parts.fragment))


def _admin_connect(base: str):
    import psycopg

    return psycopg.connect(base, autocommit=True)


def _create_database(admin, name: str, template: str | None = None) -> None:
    ident = name.replace('"', '""')
    if template:
        template = template.replace('"', '""')
        admin.execute(f'CREATE DATABASE "{ident}" TEMPLATE "{template}"')
    else:
        admin.execute(f'CREATE DATABASE "{ident}"')


def _drop_database(admin, name: str) -> None:
    ident = name.replace('"', '""')
    try:
        admin.execute(f'DROP DATABASE IF EXISTS "{ident}" WITH (FORCE)')
    except Exception:
        pass


@pytest.fixture(scope="session")
def _pg_templates():
    """Two empty databases already migrated; each test gets a private copy."""
    if not PG_MODE:
        yield None
        return
    from app import db, gas

    suffix = f"{os.getpid()}_{uuid.uuid4().hex[:8]}"
    bases = {"main": TEST_DATABASE_URL, "fuel": TEST_FUEL_DATABASE_URL}
    names = {"main": f"cer551_tpl_main_{suffix}", "fuel": f"cer551_tpl_fuel_{suffix}"}
    admins = {key: _admin_connect(url) for key, url in bases.items()}
    created = []
    try:
        for key, name in names.items():
            _create_database(admins[key], name)
            created.append((key, name))
        main = db.Database.from_url(_database_url(bases["main"], names["main"])).connect()
        try:
            db.migrate(main)
        finally:
            main.close()
        fuel = db.Database.from_url(_database_url(bases["fuel"], names["fuel"])).connect()
        try:
            gas.migrate(fuel)
        finally:
            fuel.close()
        yield {"names": names, "bases": bases}
    finally:
        for key, name in reversed(created):
            _drop_database(admins[key], name)
        for admin in admins.values():
            admin.close()


@pytest.fixture
def pg_urls(_pg_templates):
    """Isolated main/fuel PostgreSQL URLs for one test (or None on SQLite)."""
    if not PG_MODE:
        yield None
        return
    suffix = f"{os.getpid()}_{uuid.uuid4().hex[:10]}"
    names = {"main": f"cer551_main_{suffix}", "fuel": f"cer551_fuel_{suffix}"}
    bases = _pg_templates["bases"]
    admins = {key: _admin_connect(url) for key, url in bases.items()}
    created = []
    try:
        for key in ("main", "fuel"):
            _create_database(admins[key], names[key], _pg_templates["names"][key])
            created.append((key, names[key]))
        yield {
            "main": _database_url(bases["main"], names["main"]),
            "fuel": _database_url(bases["fuel"], names["fuel"]),
        }
    finally:
        for key, name in reversed(created):
            _drop_database(admins[key], name)
        for admin in admins.values():
            admin.close()


def _activate_urls(monkeypatch, urls) -> None:
    from app.config import get_settings

    if urls:
        monkeypatch.setenv("DATABASE_URL", urls["main"])
        monkeypatch.setenv("FUEL_DATABASE_URL", urls["fuel"])
        monkeypatch.delenv("DB_PATH", raising=False)
        monkeypatch.delenv("GAS_DB_PATH", raising=False)
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    # Every module that reads "today" must agree on it, or tests break whenever the
    # real date is in a different month than FIXED_TODAY.
    import app.db, app.fx, app.stats, app.insights, app.gas, app.tasks  # noqa: E401
    import app.routes_data, app.routes_misc, app.routes_gas, app.routes_plan, app.routes_more  # noqa: E401
    mods = (app.db, app.fx, app.stats, app.insights, app.gas, app.tasks,
            app.routes_data, app.routes_misc, app.routes_gas, app.routes_plan, app.routes_more)
    for mod in mods:
        monkeypatch.setattr(mod, "today", lambda: FIXED_TODAY, raising=False)


@pytest.fixture
def conn(pg_urls, monkeypatch):
    from app import db

    _activate_urls(monkeypatch, pg_urls)
    if pg_urls:
        c = db.connect()
    else:
        c = db.connect(Path(tempfile.mkdtemp(prefix="expenses-conn-")) / "t.db")
    db.migrate(c)
    yield c
    c.close()


@pytest.fixture
def fuel_conn(pg_urls, monkeypatch):
    from app import gas

    _activate_urls(monkeypatch, pg_urls)
    if pg_urls:
        c = gas.connect()
    else:
        c = gas.connect(Path(tempfile.mkdtemp(prefix="expenses-fuel-")) / "gas.db")
    gas.migrate(c)
    yield c
    c.close()


@pytest.fixture
def client(pg_urls, monkeypatch, tmp_path):
    _activate_urls(monkeypatch, pg_urls)
    if not pg_urls:
        db_path = tmp_path / "api.db"
        monkeypatch.setenv("DB_PATH", str(db_path))
        monkeypatch.setenv("GAS_DB_PATH", str(tmp_path / "gas.db"))
    from app.config import get_settings
    get_settings.cache_clear()
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


@pytest.fixture
def logged_in(client):
    client.headers.update({"X-App": "1"})
    r = client.post("/api/auth/login", json={"password": "test-password"})
    assert r.status_code == 200
    return client