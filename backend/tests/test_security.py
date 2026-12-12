"""Security baseline: response headers, HSTS and login throttling."""
import logging

import pytest

from app import auth
from app.config import get_settings


@pytest.fixture(autouse=True)
def clean_throttle():
    auth.reset_throttle()
    yield
    auth.reset_throttle()


@pytest.fixture
def throttle_env(monkeypatch):
    """Deterministic throttle settings: 3 attempts, 5 s first lock, 5 min window."""
    with monkeypatch.context() as m:
        m.setenv("LOGIN_MAX_ATTEMPTS", "3")
        m.setenv("LOGIN_BACKOFF_SECONDS", "5")
        m.setenv("LOGIN_WINDOW_SECONDS", "300")
        get_settings.cache_clear()
        yield
        get_settings.cache_clear()


def _check_common_headers(response):
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["permissions-policy"] == (
        "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    )
    csp = response.headers["content-security-policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "'unsafe-eval'" not in csp
    assert "style-src 'self' 'unsafe-inline'" in csp
    assert "img-src 'self' data: blob:" in csp
    assert "connect-src 'self'" in csp
    assert "worker-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp
    assert "base-uri 'self'" in csp
    assert "form-action 'self'" in csp


def test_headers_on_api_and_early_auth_rejection(client):
    ok = client.get("/api/health")
    assert ok.status_code == 200
    _check_common_headers(ok)

    # Responses returned before the router (401/403) must carry the headers too.
    rejected = client.get("/api/meta")
    assert rejected.status_code == 401
    _check_common_headers(rejected)

    client.headers.update({"X-App": "1"})
    assert client.post("/api/auth/login", json={"password": "test-password"}).status_code == 200
    client.headers.pop("X-App")
    csrf = client.post("/api/expenses", json={})
    assert csrf.status_code == 403
    _check_common_headers(csrf)


def test_headers_on_static_files(client, tmp_path, monkeypatch):
    from app import main as app_main

    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><html><body>built app</body></html>")
    (static / "sw.js").write_text("// service worker")
    monkeypatch.setattr(app_main, "static_dir", static)

    page = client.get("/")
    assert page.status_code == 200
    _check_common_headers(page)
    assert page.headers["cache-control"] == "no-cache"

    worker = client.get("/sw.js")
    assert worker.status_code == 200
    _check_common_headers(worker)
    assert worker.headers["cache-control"] == "no-cache"


def test_hsts_only_sent_over_https(client):
    plain = client.get("/api/health")
    assert "strict-transport-security" not in plain.headers

    proxied = client.get("/api/health", headers={"X-Forwarded-Proto": "https"})
    assert proxied.headers["strict-transport-security"] == "max-age=15552000"


def test_hsts_can_be_disabled(client, monkeypatch):
    monkeypatch.setenv("HSTS_ENABLED", "false")
    monkeypatch.setenv("HSTS_MAX_AGE", "600")
    get_settings.cache_clear()
    try:
        response = client.get("/api/health", headers={"X-Forwarded-Proto": "https"})
        assert "strict-transport-security" not in response.headers
    finally:
        get_settings.cache_clear()


def test_login_throttle_blocks_and_sets_retry_after(client, throttle_env):
    for _ in range(2):
        assert client.post("/api/auth/login", json={"password": "wrong"}, headers={"X-App": "1"}).status_code == 401

    blocked = client.post("/api/auth/login", json={"password": "wrong"}, headers={"X-App": "1"})
    assert blocked.status_code == 429
    retry = int(blocked.headers["retry-after"])
    assert retry == 5

    # A correct password does not bypass an active lock.
    still_blocked = client.post("/api/auth/login", json={"password": "test-password"}, headers={"X-App": "1"})
    assert still_blocked.status_code == 429
    assert 1 <= int(still_blocked.headers["retry-after"]) <= 5


def test_successful_login_resets_throttle(client, throttle_env):
    for _ in range(2):
        assert client.post("/api/auth/login", json={"password": "wrong"}, headers={"X-App": "1"}).status_code == 401

    ok = client.post("/api/auth/login", json={"password": "test-password"}, headers={"X-App": "1"})
    assert ok.status_code == 200

    # The two old failures are forgotten, so two more wrong attempts are 401s again.
    for _ in range(2):
        assert client.post("/api/auth/login", json={"password": "wrong"}, headers={"X-App": "1"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": "wrong"}, headers={"X-App": "1"}).status_code == 429


def test_throttle_is_per_ip_and_backs_off(monkeypatch, throttle_env):
    clock = [1000.0]
    monkeypatch.setattr(auth, "_now", lambda: clock[0])

    assert auth.record_failure("192.0.2.1") == 0
    assert auth.record_failure("192.0.2.1") == 0
    assert auth.record_failure("192.0.2.1") == 5  # third failure locks for the base backoff

    assert auth.retry_after("192.0.2.1") == 5
    assert auth.retry_after("192.0.2.2") == 0  # another address is not affected
    assert auth.record_failure("192.0.2.2") == 0

    clock[0] += 5
    assert auth.retry_after("192.0.2.1") == 0
    # Still inside the window and over the limit: the next lock doubles.
    assert auth.record_failure("192.0.2.1") == 10
    assert auth.retry_after("192.0.2.1") == 10

    clock[0] += 10
    assert auth.retry_after("192.0.2.1") == 0
    # After a full quiet window the old failures are gone and counting starts again.
    clock[0] += 300
    assert auth.retry_after("192.0.2.1") == 0
    assert auth.record_failure("192.0.2.1") == 0


def test_throttle_logs_a_clear_warning(caplog, throttle_env):
    caplog.set_level(logging.WARNING, logger="expenses.auth")
    for _ in range(3):
        auth.record_failure("203.0.113.9")
    assert any(
        "Login throttled for 203.0.113.9" in record.getMessage() and "retry after 5s" in record.getMessage()
        for record in caplog.records
    )


def test_throttle_does_not_affect_no_password_mode(tmp_path, monkeypatch):
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    monkeypatch.delenv("APP_PASSWORD_HASH", raising=False)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "open.db"))
    monkeypatch.setenv("GAS_DB_PATH", str(tmp_path / "gas.db"))
    get_settings.cache_clear()
    try:
        from fastapi.testclient import TestClient
        from app.main import app

        with TestClient(app) as client:
            client.headers.update({"X-App": "1"})
            for _ in range(10):
                assert client.post("/api/auth/login", json={"password": "anything"}).status_code == 200
        assert auth.retry_after("testclient") == 0
    finally:
        get_settings.cache_clear()
