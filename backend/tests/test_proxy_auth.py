"""Trusted reverse-proxy (Caddy/oauth2-proxy/Authelia) login."""
from app.config import get_settings


def test_proxy_auth_off_by_default(client):
    headers = {"X-Auth-Request-User": "alice", "X-Proxy-Secret": "anything"}
    assert client.get("/api/meta", headers=headers).status_code == 401


def test_proxy_auth(client, monkeypatch):
    secret = "s" * 32
    monkeypatch.setenv("PROXY_AUTH_HEADER", "X-Auth-Request-User")
    monkeypatch.setenv("PROXY_AUTH_SECRET", secret)
    get_settings.cache_clear()
    try:
        good = {"X-Auth-Request-User": "alice", "X-Proxy-Secret": secret}
        assert client.get("/api/meta", headers=good).status_code == 200
        assert client.get("/api/auth/me", headers=good).json() == {"logged_in": True, "via": "proxy"}
        # forged / incomplete requests stay locked out
        assert client.get("/api/meta", headers={"X-Auth-Request-User": "alice"}).status_code == 401
        assert client.get("/api/meta", headers={**good, "X-Proxy-Secret": "wrong"}).status_code == 401
        assert client.get("/api/meta", headers={"X-Proxy-Secret": secret}).status_code == 401
        # writes still need the X-App CSRF header
        assert client.post("/api/auth/logout", headers=good).status_code == 403
    finally:
        monkeypatch.delenv("PROXY_AUTH_HEADER", raising=False)
        monkeypatch.delenv("PROXY_AUTH_SECRET", raising=False)
        get_settings.cache_clear()
