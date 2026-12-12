"""FastAPI application: API under /api, the built front end everywhere else."""
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import auth, gas, tasks
from .config import get_settings
from .db import init_db, redact_url
from .routes_data import router as data_router
from .routes_misc import router as misc_router
from .routes_plan import router as plan_router
from .routes_gas import router as gas_router
from .routes_more import router as more_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("expenses")

PUBLIC_API = {"/api/auth/login", "/api/auth/me", "/api/health", "/api/ready"}
# No inline scripts or eval: the Vite build loads only same-origin module files. Inline styles are
# needed by Svelte style attributes and ECharts tooltips. worker-src allows the PWA service worker,
# img-src allows the manifest icons and canvas snapshots, and connect-src keeps fetch to this origin.
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "connect-src 'self'; font-src 'self' data:; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'; "
    "base-uri 'self'; form-action 'self'; object-src 'none'"
)
# The app needs none of these browser capabilities; deny them explicitly.
PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"


def _add_security_headers(request: Request, response: Response) -> Response:
    """Apply the same browser protections to API, page and asset responses.

    Called for early middleware returns too, so a 401/403 does not answer without the headers.
    """
    response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
    settings = get_settings()
    # HSTS is only meaningful (and only safe) over TLS. A plain-HTTP LAN install must never
    # receive it, or the browser would pin HTTPS for a host that does not serve it.
    if settings.hsts_enabled and auth.is_https(request):
        response.headers.setdefault("Strict-Transport-Security", f"max-age={settings.hsts_max_age}")
    return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    if not auth.password_required():
        log.warning("No APP_PASSWORD (or APP_PASSWORD_HASH) set: the app is open to anyone who can reach it.")
    log.info(
        "Database: backend=%s url=%s",
        s.database_url.split(":", 1)[0] or "?", redact_url(s.database_url),
    )
    log.info(
        "Fuel database: backend=%s url=%s",
        s.fuel_database_url.split(":", 1)[0] or "?", redact_url(s.fuel_database_url),
    )
    init_db()
    gas.init_db()
    tasks.start()
    yield
    tasks.stop()


app = FastAPI(title="Expenses", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in PUBLIC_API:
        if auth.password_required() and not auth.is_authenticated(request):
            return _add_security_headers(request, JSONResponse({"detail": "Not logged in"}, status_code=401))
    if path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
        # Browsers can't add custom headers to cross-site requests without CORS, which we never allow.
        if request.headers.get("x-app") != "1":
            return _add_security_headers(request, JSONResponse({"detail": "Missing X-App header"}, status_code=403))
    response = await call_next(request)
    if path.startswith("/assets/") and response.status_code == 200:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"  # file names are content-hashed
    return _add_security_headers(request, response)


app.include_router(misc_router)
app.include_router(data_router)
app.include_router(plan_router)
app.include_router(gas_router)
app.include_router(more_router)


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"], include_in_schema=False)
def api_not_found(rest: str):
    return JSONResponse({"detail": "Not found"}, status_code=404)


# ------------------------------------------------------------------ front end
static_dir: Path = get_settings().static_dir
if (static_dir / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=static_dir / "assets"), name="assets")

NO_CACHE = {"Cache-Control": "no-cache"}


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    candidate = (static_dir / path).resolve()
    if path and candidate.is_file() and static_dir.resolve() in candidate.parents:
        headers = NO_CACHE if candidate.name in ("sw.js", "manifest.webmanifest", "index.html") else {
            "Cache-Control": "public, max-age=86400"}
        return FileResponse(candidate, headers=headers)
    index = static_dir / "index.html"
    if index.is_file():
        return FileResponse(index, headers=NO_CACHE)
    return Response("Front end not built. Run `npm run build` in frontend/.", status_code=503, media_type="text/plain")
