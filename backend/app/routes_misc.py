"""Login, statistics, data checks, import/export and backups."""
import hashlib
import logging
import re
from dataclasses import asdict
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from . import auth, currencies, stats
from .checks import run_checks
from .config import get_settings
from .db import Connection, check_readiness, get_db, last_modified, today
from .importer import export_csv, import_csv
from .models import Login
from .version import get_version
from .tasks import backup_now

router = APIRouter(prefix="/api")
log = logging.getLogger("expenses")

MONTH = re.compile(r"^\d{4}-\d{2}$")


def _month(v: str | None, name: str) -> str | None:
    if v is not None and not MONTH.match(v):
        raise HTTPException(422, f"{name} must look like YYYY-MM")
    return v


def _month_or_day(v: str | None, name: str) -> str | None:
    """YYYY-MM (whole months) or YYYY-MM-DD (e.g. the last 30 days)."""
    if v is None or MONTH.match(v):
        return v
    try:
        date.fromisoformat(v)
    except ValueError:
        raise HTTPException(422, f"{name} must look like YYYY-MM or YYYY-MM-DD")
    if len(v) != 10:
        raise HTTPException(422, f"{name} must look like YYYY-MM or YYYY-MM-DD")
    return v


def _basis(v: str) -> str:
    if v not in ("paid", "spread"):
        raise HTTPException(422, "basis must be 'paid' or 'spread'")
    return v


def _ccy(conn, v: str | None) -> str:
    """Resolve and validate a display currency against the enabled set.

    Omitted means the configured primary.  Unsupported or currently disabled
    currencies are rejected with a clear 422 instead of silently showing a
    CHF/EUR conversion.
    """
    code = currencies.normalise(v) or currencies.get_config(conn)["primary"]
    if not currencies.is_enabled(conn, code):
        enabled = ", ".join(currencies.get_config(conn)["enabled"])
        raise HTTPException(422, f"ccy must be one of the enabled currencies: {enabled}")
    return code


def _code_version() -> str:
    """Fingerprint of the app's code: a new version must not be answered with "304, keep your old copy"."""
    h = hashlib.sha1()
    files = sorted(Path(__file__).parent.glob("*.[ps][yq]*"))
    files += sorted((Path(__file__).parent / "db").glob("*.py"))
    for f in files:
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


CODE_VERSION = _code_version()


def cached(request: Request, conn: Connection, build) -> Response:
    """ETag on (code version, data version, URL, today): the browser re-uses the last answer until something changes."""
    tag = '"' + hashlib.sha1(f"{CODE_VERSION}|{last_modified(conn)}|{request.url}|{today()}".encode()).hexdigest()[:20] + '"'
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers={"ETag": tag})
    return JSONResponse(build(), headers={"ETag": tag, "Cache-Control": "private, no-cache"})


# ------------------------------------------------------------------ auth
@router.post("/auth/login")
def login(body: Login, request: Request, response: Response):
    if not auth.password_required():
        return {"ok": True}
    ip = auth.client_ip(request)
    retry = auth.retry_after(ip)
    if retry:
        log.info("Login blocked for %s: retry after %ss", ip, retry)
        raise HTTPException(429, "Too many attempts", headers={"Retry-After": str(retry)})
    if not auth.check_password(body.password):
        retry = auth.record_failure(ip)
        if retry:
            raise HTTPException(429, "Too many attempts", headers={"Retry-After": str(retry)})
        raise HTTPException(401, "Wrong password")
    auth.reset_throttle(ip)
    response.set_cookie(
        auth.COOKIE, auth.make_token(), max_age=get_settings().session_days * 86400,
        httponly=True, samesite="lax", secure=auth.is_https(request), path="/",
    )
    return {"ok": True}


@router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(request: Request):
    if not auth.password_required():
        return {"logged_in": True}
    if auth.valid_token(request.cookies.get(auth.COOKIE)):
        return {"logged_in": True}
    if auth.proxy_user(request):
        return {"logged_in": True, "via": "proxy"}
    return {"logged_in": False}


@router.get("/health")
def health():
    """Process liveness + version.  Readiness (DB/migrations) is /api/ready."""
    return {"ok": True, "version": get_version()}


@router.get("/ready")
def ready():
    """Public readiness: DB reachable, migrations complete, schema not newer."""
    result = check_readiness()
    return JSONResponse(result, status_code=200 if result["ok"] else 503)


# ------------------------------------------------------------------ stats
@router.get("/stats/month")
def stats_month(request: Request, month: str | None = None, basis: str = "spread", ccy: str | None = None,
                conn: Connection = Depends(get_db)):
    month = _month(month, "month") or today().isoformat()[:7]
    return cached(request, conn, lambda: stats.month_summary(conn, month, _basis(basis), _ccy(conn, ccy)))


@router.get("/stats/overview")
def stats_overview(request: Request, basis: str = "spread", start: str | None = None, end: str | None = None,
                   excl_travel: bool = False, excl_rent: bool = False, ccy: str | None = None,
                   conn: Connection = Depends(get_db)):
    _month_or_day(start, "start"), _month_or_day(end, "end")
    return cached(request, conn, lambda: stats.overview(conn, _basis(basis), start, end, excl_travel, excl_rent, _ccy(conn, ccy)))


def _required_period_bound(value: str | None, name: str) -> str:
    if value is None:
        raise HTTPException(422, f"{name} is required (YYYY-MM or YYYY-MM-DD)")
    if MONTH.match(value):
        try:
            stats.month_bounds(value)
        except ValueError:
            raise HTTPException(422, f"{name} must be a real month (YYYY-MM)")
        return value
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise HTTPException(422, f"{name} must look like YYYY-MM or YYYY-MM-DD")
    # fromisoformat also accepts basic (20260901) and week (2026-W01-1) forms; the API does not.
    if len(value) != 10 or parsed.isoformat() != value:
        raise HTTPException(422, f"{name} must look like YYYY-MM or YYYY-MM-DD")
    return value


def _period_dates(start_arg: str, end_arg: str, start_name: str, end_name: str) -> tuple[str, str]:
    """Expand YYYY-MM to whole months, keep YYYY-MM-DD as-is, and reject reversed ranges."""
    start = start_arg if len(start_arg) == 10 else stats.month_bounds(start_arg)[0].isoformat()
    end = end_arg if len(end_arg) == 10 else stats.month_bounds(end_arg)[1].isoformat()
    if start > end:
        raise HTTPException(422, f"{start_name} must be on or before {end_name}")
    return start, end


@router.get("/stats/compare")
def stats_compare(request: Request, basis: str = "spread", ccy: str | None = None,
                  excl_travel: bool = False, excl_rent: bool = False,
                  a_start: str | None = None, a_end: str | None = None,
                  b_start: str | None = None, b_end: str | None = None,
                  conn: Connection = Depends(get_db)):
    """Two-period comparison (Q2): same canonical layer, validation and cache as /stats/overview.

    Bounds are required and accept YYYY-MM (whole month) or YYYY-MM-DD (custom range).
    """
    a_start = _required_period_bound(a_start, "a_start")
    a_end = _required_period_bound(a_end, "a_end")
    b_start = _required_period_bound(b_start, "b_start")
    b_end = _required_period_bound(b_end, "b_end")
    a_start, a_end = _period_dates(a_start, a_end, "a_start", "a_end")
    b_start, b_end = _period_dates(b_start, b_end, "b_start", "b_end")
    return cached(request, conn, lambda: stats.compare(
        conn, _basis(basis), a_start, a_end, b_start, b_end, excl_travel, excl_rent, _ccy(conn, ccy)
    ))


@router.get("/stats/trips")
def stats_trips(request: Request, ccy: str | None = None, conn: Connection = Depends(get_db)):
    return cached(request, conn, lambda: stats.trips_summary(conn, _ccy(conn, ccy)))


@router.get("/stats/cards")
def stats_cards(request: Request, start: str | None = None, end: str | None = None, ccy: str | None = None,
                conn: Connection = Depends(get_db)):
    cur = today().isoformat()[:7]
    end = _month(end, "end") or cur
    start = _month(start, "start") or stats.add_months(end, -11)
    return cached(request, conn, lambda: stats.cards_table(conn, start, end, _ccy(conn, ccy)))


@router.get("/checks")
def checks(conn: Connection = Depends(get_db)):
    return run_checks(conn)


# ------------------------------------------------------------------ import / export / backup
@router.post("/import")
async def import_file(file: UploadFile = File(...), mode: str = Form("append"), dry_run: bool = Form(True),
                      conn: Connection = Depends(get_db)):
    data = await file.read()
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(413, "File too large (max 20 MB)")
    try:
        rep = import_csv(conn, data, mode=mode, dry_run=dry_run)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return asdict(rep)


@router.get("/export.csv")
def export(conn: Connection = Depends(get_db)):
    return Response(
        export_csv(conn), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="expenses-{today().isoformat()}.csv"'},
    )


@router.get("/backup.db")
def download_backup():
    path = backup_now()
    return FileResponse(path, media_type="application/vnd.sqlite3", filename=path.name)


@router.get("/backups")
def list_backups():
    d = get_settings().backup_dir
    if not d.exists():
        return []
    # Nightly files use the logical name; pre-migration copies use the source
    # file's stem, so include both patterns (a custom DB_PATH is common).
    files = (
        set(d.glob("expenses-*.db")) | set(d.glob("expenses-*.dump"))
        | set(d.glob("*-premigrate-*.db")) | set(d.glob("*-premigrate-*.dump"))
    )
    return [{"name": f.name, "size": f.stat().st_size} for f in sorted(files, reverse=True)]
