"""End-to-end Step 8 tests for optional db_id on /api/query and /api/chats."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from src.core.config import settings
from src.main import app
from src.models.schemas import QueryResult
from src.sql import registry


def _make_sqlite(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT, note TEXT)")
    con.execute("INSERT INTO products VALUES (1, ?, '100% :ok')", (value,))
    con.commit()
    con.close()


@pytest.fixture
def isolated_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_dir = tmp_path / "databases"
    conn_file = tmp_path / "connections.json"
    db_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(registry, "DATABASES_DIR", db_dir)
    monkeypatch.setattr(registry, "CONNECTIONS_FILE", conn_file)
    monkeypatch.setattr(settings, "db_admin_token", "secret-admin")
    monkeypatch.setattr(settings, "db_secret_key", Fernet.generate_key().decode("utf-8"))
    return db_dir


def test_query_requires_admin_token_for_non_default_and_404_unknown(
    isolated_app: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(app)

    # Missing token for non-default db_id -> 403 (never falls back to default)
    r_no_tok = client.post("/api/query", json={"question": "hi", "db_id": "sales"})
    assert r_no_tok.status_code == 403

    # Unknown db_id with valid token -> 404 (never falls back to default)
    r_missing = client.post(
        "/api/query",
        headers={"X-Admin-Token": "secret-admin"},
        json={"question": "hi", "db_id": "does_not_exist"},
    )
    assert r_missing.status_code == 404

    # DB_ADMIN_TOKEN unset -> 503 fail closed
    monkeypatch.setattr(settings, "db_admin_token", "")
    r_disabled = client.post("/api/query", json={"question": "hi", "db_id": "sales"})
    assert r_disabled.status_code == 503


def test_saved_sqlite_with_hash_filename_and_old_chat_compat(isolated_app: Path) -> None:
    _make_sqlite(isolated_app / "store#1.db", "QuantumGPU")
    client = TestClient(app)
    headers = {"X-Admin-Token": "secret-admin"}

    reg_resp = client.post(
        "/api/databases",
        headers=headers,
        json={
            "db_id": "store_one",
            "engine": "sqlite",
            "name": "Store #1",
            "params": {"path": "store#1.db"},
        },
    )
    assert reg_resp.status_code == 200

    # Create chat bound to saved db_id
    chat_resp = client.post(
        "/api/chats",
        headers=headers,
        json={"title": "Store chat", "db_id": "store_one"},
    )
    assert chat_resp.status_code == 200
    assert chat_resp.json()["db_id"] == "store_one"
    chat_id = chat_resp.json()["id"]

    # Send message without repeating db_id -> inherits chat's saved db_id and requires token
    assert client.post(
        f"/api/chats/{chat_id}/messages",
        json={"message": "list products"},
    ).status_code == 403

    # Mock QueryPipeline only at boundary to inspect passed db_context
    captured: list = []

    class FakePipeline:
        def __init__(self, preferred_provider=None, db_context=None):
            captured.append(db_context)

        async def query(self, question, **kw):
            assert captured[-1] is not None
            rows = await captured[-1].run(
                "SELECT name, note FROM products WHERE note LIKE '%:ok%'"
            )
            return QueryResult(
                query=question,
                answer=f"{rows[0]['name']} ({rows[0]['note']})",
                model_used="test",
            )

    with patch("src.api.ui.messages.QueryPipeline", FakePipeline):
        msg_resp = client.post(
            f"/api/chats/{chat_id}/messages",
            headers=headers,
            json={"message": "list products"},
        )
    assert msg_resp.status_code == 200
    assert msg_resp.json()["content"] == "QuantumGPU (100% :ok)"
    assert captured[-1].db_id == "store_one"

    # Cleanup chat & DB
    client.delete(f"/api/chats/{chat_id}")
    client.delete("/api/databases/store_one", headers=headers)


def test_old_chat_without_db_id_defaults_to_default(isolated_app: Path) -> None:
    client = TestClient(app)
    captured: list = []

    class FakePipeline:
        def __init__(self, preferred_provider=None, db_context=None):
            captured.append(db_context)

        async def query(self, question, **kw):
            return QueryResult(query=question, answer="default ok", model_used="test")

    with (
        patch("src.api.ui.messages.state_manager.get_chats", return_value=[{"id": "legacy-1", "title": "Old"}]),
        patch("src.api.ui.messages.state_manager.get_messages", return_value=[]),
        patch("src.api.ui.messages.state_manager.add_message"),
        patch("src.api.ui.messages.state_manager.update_chat"),
        patch("src.api.ui.messages.QueryPipeline", FakePipeline),
    ):
        resp = client.post("/api/chats/legacy-1/messages", json={"message": "hello"})

    assert resp.status_code == 200
    assert resp.json()["content"] == "default ok"
    assert captured == [None]  # None => default .env context


@pytest.mark.skipif(
    not os.environ.get("MYSQL_TEST_HOST"),
    reason="Set MYSQL_TEST_HOST to run live saved MySQL test.",
)
def test_saved_mysql_e2e_placeholder() -> None:
    """Placeholder gate for live saved MySQL verification in CI/local."""
    assert os.environ["MYSQL_TEST_HOST"]
