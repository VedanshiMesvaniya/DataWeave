"""Tests for saved DB registry, Fernet secrets, admin auth, and /api/databases routes."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from src.core.config import settings
from src.main import app
from src.sql import registry
from src.sql.secrets import SecretKeyError, decrypt_secret, encrypt_secret


def _make_sqlite(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    con.execute("INSERT INTO items VALUES (1, 'Widget')")
    con.commit()
    con.close()


@pytest.fixture
def isolated_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_dir = tmp_path / "databases"
    conn_file = tmp_path / "connections.json"
    db_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(registry, "DATABASES_DIR", db_dir)
    monkeypatch.setattr(registry, "CONNECTIONS_FILE", conn_file)
    return db_dir, conn_file


def test_fernet_roundtrip_and_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "db_secret_key", "")
    with pytest.raises(SecretKeyError):
        encrypt_secret("top-secret")

    key = Fernet.generate_key().decode("utf-8")
    monkeypatch.setattr(settings, "db_secret_key", key)
    token = encrypt_secret("top-secret")
    assert token != "top-secret"
    assert decrypt_secret(token) == "top-secret"
    assert encrypt_secret("") == ""
    assert decrypt_secret("") == ""


def test_validate_db_id_and_sqlite_containment(isolated_registry) -> None:
    assert registry.validate_db_id("sales_2026-q1") == "sales_2026-q1"

    for bad in ("default", "UPPER", "has space", "bad/id", "../escape", ""):
        with pytest.raises(registry.RegistryError):
            registry.validate_db_id(bad)

    for bad_path in ("../secret.db", "/etc/passwd", "sub/../../outside.db", ""):
        with pytest.raises(registry.RegistryError):
            registry.resolve_sqlite_path(bad_path)


def test_admin_token_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(app)
    monkeypatch.setattr(settings, "db_admin_token", "")
    resp = client.get("/api/databases/engines")
    assert resp.status_code == 503

    monkeypatch.setattr(settings, "db_admin_token", "real-token")
    assert client.get("/api/databases/engines").status_code == 403
    assert client.get(
        "/api/databases/engines", headers={"X-Admin-Token": "wrong"}
    ).status_code == 403
    ok = client.get(
        "/api/databases/engines", headers={"X-Admin-Token": "real-token"}
    )
    assert ok.status_code == 200
    keys = {e["key"] for e in ok.json()["engines"]}
    assert "sqlite" in keys and "mysql" in keys
    assert "postgres" not in keys and "mssql" not in keys and "oracle" not in keys


def test_databases_crud_lifecycle_sqlite(
    isolated_registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_dir, conn_file = isolated_registry
    _make_sqlite(db_dir / "demo.db")
    monkeypatch.setattr(settings, "db_admin_token", "admin-123")
    monkeypatch.setattr(settings, "db_secret_key", Fernet.generate_key().decode("utf-8"))
    headers = {"X-Admin-Token": "admin-123"}
    client = TestClient(app)

    # Test traversal rejected cleanly
    bad_test = client.post(
        "/api/databases/test",
        headers=headers,
        json={"engine": "sqlite", "params": {"path": "../outside.db"}},
    )
    assert bad_test.status_code == 200
    assert bad_test.json()["ok"] is False

    # Disabled engine refused
    disabled = client.post(
        "/api/databases/test",
        headers=headers,
        json={"engine": "postgres", "params": {"host": "127.0.0.1"}},
    )
    assert disabled.status_code == 400

    # Valid SQLite test
    good_test = client.post(
        "/api/databases/test",
        headers=headers,
        json={"engine": "sqlite", "params": {"path": "demo.db"}},
    )
    assert good_test.status_code == 200
    assert good_test.json() == {"ok": True, "error": None}

    # Save connection (value sampling defaults to False)
    created = client.post(
        "/api/databases",
        headers=headers,
        json={
            "db_id": "demo_db",
            "engine": "sqlite",
            "name": "Demo DB",
            "params": {"path": "demo.db"},
        },
    )
    assert created.status_code == 200
    body = created.json()
    assert body["db_id"] == "demo_db"
    assert body["allow_value_sampling"] is False
    assert "password" not in json.dumps(body).lower().replace("has_password", "")

    # List includes default + demo_db
    listed = client.get("/api/databases", headers=headers)
    assert listed.status_code == 200
    ids = [d["db_id"] for d in listed.json()["databases"]]
    assert ids == ["default", "demo_db"]

    # Refuse deleting default
    assert client.delete("/api/databases/default", headers=headers).status_code == 400

    # Delete saved DB
    deleted = client.delete("/api/databases/demo_db", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "deleted"
    assert conn_file.exists()
    assert "demo_db" not in json.loads(conn_file.read_text(encoding="utf-8"))
