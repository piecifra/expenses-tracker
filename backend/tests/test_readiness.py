"""Public liveness/readiness endpoints and schema-version reporting."""
from __future__ import annotations

from app import db
from app.config import get_settings


def test_health_has_version_and_ready_is_public(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["ok"] is True
    assert health.json()["version"]

    ready = client.get("/api/ready")
    assert ready.status_code == 200
    body = ready.json()
    assert body["ok"] is True
    assert body["checks"]["main"]["complete"] is True
    assert body["checks"]["fuel"]["complete"] is True


def test_ready_returns_503_for_newer_schema(client):
    database = db.get_database()
    conn = database.connect()
    try:
        if conn.dialect.name == "sqlite":
            conn.execute("PRAGMA user_version = 99")
        else:
            conn.execute(
                "INSERT INTO schema_migrations(version, name, backend, checksum, applied_at) "
                "VALUES (99, 'future', 'postgresql', 'x', '2026-01-01T00:00:00')"
            )
        conn.commit()
    finally:
        conn.close()
    response = client.get("/api/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["ok"] is False
    assert body["checks"]["main"]["newer"] is True
    assert body["checks"]["main"]["complete"] is False
