"""Single-user login: one password (from the environment) and a signed session cookie."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import math
import secrets
import sys
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field

from fastapi import HTTPException, Request

from .config import get_settings

COOKIE = "exp_session"
PBKDF2_ITER = 390_000
log = logging.getLogger("expenses.auth")


@dataclass
class _AttemptState:
    """Failed logins for one client IP. Kept in memory: one process, one set of counters."""

    failures: deque[float] = field(default_factory=lambda: deque(maxlen=256))
    blocked_until: float = 0.0
    strikes: int = 0
    last_seen: float = 0.0


# Bounded so a stream of random client addresses cannot grow memory without limit.
_MAX_TRACKED_CLIENTS = 4096
_attempts: OrderedDict[str, _AttemptState] = OrderedDict()
_lock = threading.Lock()


def _now() -> float:
    return time.monotonic()


def password_required() -> bool:
    """Login is optional: with no APP_PASSWORD / APP_PASSWORD_HASH the app runs without it."""
    s = get_settings()
    return bool(s.password or s.password_hash)


def hash_password(password: str, iterations: int = PBKDF2_ITER) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), iterations)
    return f"pbkdf2_sha256:{iterations}:{salt}:{dk.hex()}"  # no "$" so it is safe in .env files


def _check_hash(password: str, encoded: str) -> bool:
    try:
        algo, iterations, salt, digest = encoded.split(":")
        assert algo == "pbkdf2_sha256"
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations))
        return hmac.compare_digest(dk.hex(), digest)
    except Exception:
        return False


def check_password(password: str) -> bool:
    s = get_settings()
    if s.password_hash:
        return _check_hash(password, s.password_hash)
    if s.password:
        return hmac.compare_digest(password.encode(), s.password.encode())
    return False


def client_ip(request: Request) -> str:
    """The address login throttling is keyed on.

    Uvicorn runs with --proxy-headers --forwarded-allow-ips "*" (see the Dockerfile), so it
    trusts the first X-Forwarded-For hop as request.client. The reverse proxy must therefore
    overwrite/sanitize that header with the real client address; appending to a
    client-supplied value (for example nginx's $proxy_add_x_forwarded_for) would let the
    client choose its throttle bucket. We read only request.client so the header is parsed
    in exactly one place.
    """
    return request.client.host if request.client else "unknown"


def _state(ip: str, now: float) -> _AttemptState:
    state = _attempts.get(ip)
    if state is None:
        if len(_attempts) >= _MAX_TRACKED_CLIENTS:
            _attempts.popitem(last=False)  # oldest bucket
        state = _AttemptState()
        _attempts[ip] = state
    else:
        _attempts.move_to_end(ip)
    state.last_seen = now
    return state


def _prune(state: _AttemptState, now: float) -> None:
    cutoff = now - get_settings().login_window_seconds
    while state.failures and state.failures[0] <= cutoff:
        state.failures.popleft()
    if state.blocked_until <= now and not state.failures:
        state.strikes = 0


def retry_after(ip: str) -> int:
    """Seconds the IP must wait, or 0 when it may try a login now."""
    with _lock:
        state = _attempts.get(ip)
        if state is None:
            return 0
        now = _now()
        _prune(state, now)
        if state.blocked_until > now:
            return max(1, math.ceil(state.blocked_until - now))
        if not state.failures:
            _attempts.pop(ip, None)
        return 0


def record_failure(ip: str) -> int:
    """Remember a failed attempt and return the new Retry-After, or 0 while still under the limit.

    The first lock lasts LOGIN_BACKOFF_SECONDS; each further failed attempt while the
    window still holds older failures doubles it, capped at the window length. A successful
    login (reset_throttle) or a quiet window starts from zero again.
    """
    settings = get_settings()
    with _lock:
        now = _now()
        state = _state(ip, now)
        _prune(state, now)
        state.failures.append(now)
        if len(state.failures) < settings.login_max_attempts:
            return 0
        state.strikes += 1
        delay = min(settings.login_window_seconds,
                    settings.login_backoff_seconds * (2 ** min(state.strikes - 1, 20)))
        state.blocked_until = now + delay
        count = len(state.failures)
    retry = max(1, math.ceil(delay))
    log.warning(
        "Login throttled for %s after %d failed attempts; retry after %ss",
        ip, count, retry,
    )
    return retry


def reset_throttle(ip: str | None = None) -> None:
    """Forget failures for one IP (successful login), or every IP when called without one."""
    with _lock:
        if ip is None:
            _attempts.clear()
        else:
            _attempts.pop(ip, None)


def _sign(payload: bytes) -> str:
    key = get_settings().secret_key.encode()
    return base64.urlsafe_b64encode(hmac.new(key, payload, hashlib.sha256).digest()).decode().rstrip("=")


def make_token() -> str:
    exp = int(time.time()) + get_settings().session_days * 86400
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"{payload}.{_sign(payload.encode())}"


def valid_token(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    payload, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(payload.encode())):
        return False
    try:
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return int(data["exp"]) > time.time()
    except Exception:
        return False


def is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    forwarded = request.headers.get("x-forwarded-proto", "")
    return forwarded.split(",")[0].strip().lower() == "https"


PROXY_SECRET_HEADER = "x-proxy-secret"


def proxy_user(request: Request) -> str | None:
    """User name vouched for by a trusted reverse proxy (e.g. Caddy + oauth2-proxy/Authelia), else None.

    Off unless both PROXY_AUTH_HEADER and PROXY_AUTH_SECRET are set. The proxy must also send
    PROXY_AUTH_SECRET in X-Proxy-Secret, so the user header can't be forged by anything that
    reaches the app without going through the proxy.
    """
    s = get_settings()
    if not (s.proxy_auth_header and s.proxy_auth_secret):
        return None
    sent = request.headers.get(PROXY_SECRET_HEADER, "")
    if not sent or not hmac.compare_digest(sent.encode(), s.proxy_auth_secret.encode()):
        return None
    return request.headers.get(s.proxy_auth_header, "").strip() or None


def is_authenticated(request: Request) -> bool:
    return valid_token(request.cookies.get(COOKIE)) or proxy_user(request) is not None


def require_auth(request: Request) -> None:
    if not is_authenticated(request):
        raise HTTPException(status_code=401, detail="Not logged in")


if __name__ == "__main__":  # python -m app.auth 'my password'  -> prints a value for APP_PASSWORD_HASH
    if len(sys.argv) != 2:
        print("usage: python -m app.auth 'your password'")
        sys.exit(1)
    print(hash_password(sys.argv[1]))
