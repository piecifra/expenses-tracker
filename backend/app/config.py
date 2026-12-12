"""Settings, read once from environment variables."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .db.urls import is_sqlite_url, sqlite_path_from_url, sqlite_url_for_path


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_url: str
    fuel_database_url: str
    db_connect_timeout: float
    db_path: Path
    gas_db_path: Path
    backup_dir: Path
    static_dir: Path
    password: str | None
    password_hash: str | None
    secret_key: str
    session_days: int
    hsts_enabled: bool
    hsts_max_age: int
    login_max_attempts: int
    login_window_seconds: int
    login_backoff_seconds: int
    tz: str
    backup_hour: int
    backup_keep: int
    fx_url: str
    fx_enabled: bool
    default_fx: float
    background_tasks: bool
    exports_dir: Path
    reports_dir: Path
    export_keep: int
    smtp_host: str | None
    smtp_port: int
    smtp_user: str | None
    smtp_password: str | None
    smtp_from: str | None
    smtp_ssl: bool
    report_email: str | None
    proxy_auth_header: str | None = None
    proxy_auth_secret: str | None = None


def _secret_key(data_dir: Path) -> str:
    env = os.environ.get("SECRET_KEY")
    if env:
        return env
    path = data_dir / "secret.key"
    if path.exists():
        return path.read_text().strip()
    key = secrets.token_urlsafe(48)
    path.write_text(key)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return key


def _database_url(url_var: str, legacy_var: str, default_path: Path) -> str:
    """URL env var wins; legacy path is honoured when the URL is unset."""
    url = os.environ.get(url_var)
    if url:
        return url
    legacy = os.environ.get(legacy_var)
    if legacy:
        return sqlite_url_for_path(legacy)
    return sqlite_url_for_path(default_path)


def _sqlite_path(url: str, fallback: Path) -> Path:
    if not is_sqlite_url(url):
        return fallback
    try:
        return Path(sqlite_path_from_url(url))
    except ValueError:
        return fallback


@lru_cache
def get_settings() -> Settings:
    data_dir = Path(os.environ.get("DATA_DIR", "/data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    backup_dir = Path(os.environ.get("BACKUP_DIR", str(data_dir / "backups")))
    static_dir = Path(os.environ.get("STATIC_DIR", str(Path(__file__).resolve().parent.parent / "static")))
    database_url = _database_url("DATABASE_URL", "DB_PATH", data_dir / "expenses.db")
    fuel_database_url = _database_url("FUEL_DATABASE_URL", "GAS_DB_PATH", data_dir / "gas.db")
    return Settings(
        data_dir=data_dir,
        database_url=database_url,
        fuel_database_url=fuel_database_url,
        db_connect_timeout=float(os.environ.get("DB_CONNECT_TIMEOUT") or "10"),
        db_path=_sqlite_path(database_url, data_dir / "expenses.db"),
        gas_db_path=_sqlite_path(fuel_database_url, data_dir / "gas.db"),
        backup_dir=backup_dir,
        static_dir=static_dir,
        password=os.environ.get("APP_PASSWORD") or None,
        password_hash=os.environ.get("APP_PASSWORD_HASH") or None,
        secret_key=_secret_key(data_dir),
        session_days=int(os.environ.get("SESSION_DAYS", "90")),
        hsts_enabled=_bool("HSTS_ENABLED", True),
        hsts_max_age=max(0, int(os.environ.get("HSTS_MAX_AGE", "15552000"))),
        login_max_attempts=max(1, int(os.environ.get("LOGIN_MAX_ATTEMPTS", "5"))),
        login_window_seconds=max(1, int(os.environ.get("LOGIN_WINDOW_SECONDS", "900"))),
        login_backoff_seconds=max(1, int(os.environ.get("LOGIN_BACKOFF_SECONDS", "60"))),
        tz=os.environ.get("TZ", "Europe/Zurich"),
        backup_hour=int(os.environ.get("BACKUP_HOUR", "3")),
        backup_keep=int(os.environ.get("BACKUP_KEEP", "14")),
        fx_url=os.environ.get("FX_URL", "https://api.frankfurter.dev/v1"),
        fx_enabled=_bool("FX_ENABLED", True),
        default_fx=float(os.environ.get("DEFAULT_FX", "1.07")),
        background_tasks=_bool("BACKGROUND_TASKS", True),
        exports_dir=Path(os.environ.get("EXPORTS_DIR", str(data_dir / "exports"))),
        reports_dir=Path(os.environ.get("REPORTS_DIR", str(data_dir / "reports"))),
        export_keep=int(os.environ.get("EXPORT_KEEP", os.environ.get("BACKUP_KEEP", "14"))),
        smtp_host=os.environ.get("SMTP_HOST") or None,
        smtp_port=int(os.environ.get("SMTP_PORT", "587")),
        smtp_user=os.environ.get("SMTP_USER") or None,
        smtp_password=os.environ.get("SMTP_PASSWORD") or None,
        smtp_from=os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER") or None,
        smtp_ssl=_bool("SMTP_SSL", False),
        report_email=os.environ.get("REPORT_EMAIL") or None,
        proxy_auth_header=os.environ.get("PROXY_AUTH_HEADER") or None,
        proxy_auth_secret=os.environ.get("PROXY_AUTH_SECRET") or None,
    )
