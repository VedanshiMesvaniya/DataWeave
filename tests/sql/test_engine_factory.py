"""Tests for SQLAlchemy engine factory, Inspector introspection, and error handling."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.sql.context import DatabaseContext, DatabasePolicy, schema_document_id_for
from src.sql.dialects import get_dialect_profile
from src.sql.engine_factory import (
    build_engine,
    dispose_all_engines,
    dispose_engine,
    get_or_create_engine,
    is_non_retryable_db_error,
    run_engine_query,
    scrub_secrets,
    probe_engine_connection,
)
from src.sql.introspection import introspect_schema
from src.sql.retriever import SQLRetriever
from src.sql.safety.columns import ColumnRegistry


def _make_sample_sqlite(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript(
        """
        PRAGMA foreign_keys = ON;
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            note TEXT
        );
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            FOREIGN KEY (customer_id) REFERENCES customers(id)
        );
        CREATE VIEW active_orders AS SELECT id, customer_id, amount FROM orders WHERE amount > 0;
        INSERT INTO customers (id, name, note) VALUES (1, 'Acme', 'ratio: 100% ok :name');
        INSERT INTO orders (id, customer_id, amount) VALUES (10, 1, 250.0);
        INSERT INTO orders (id, customer_id, amount) VALUES (11, 1, 500.0);
        """
    )
    con.commit()
    con.close()


@pytest.mark.asyncio
async def test_sqlite_hash_filename_colons_and_percents(tmp_path: Path) -> None:
    db_path = tmp_path / "sales#2026.db"
    _make_sample_sqlite(db_path)

    profile = get_dialect_profile("sqlite")
    engine = build_engine(profile, {"path": str(db_path)})
    try:
        rows = await run_engine_query(
            engine,
            profile,
            "SELECT name, note FROM customers WHERE note LIKE '%:name%' AND note != ':literal'",
            max_rows=10,
        )
        assert rows == [{"name": "Acme", "note": "ratio: 100% ok :name"}]

        # Hard row cap via fetchmany even with large max_rows query
        limited = await run_engine_query(
            engine,
            profile,
            "SELECT id, amount FROM orders ORDER BY id",
            max_rows=1,
        )
        assert len(limited) == 1
        assert limited[0]["id"] == 10
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_inspector_introspection_and_column_registry(tmp_path: Path) -> None:
    db_path = tmp_path / "inspect.db"
    _make_sample_sqlite(db_path)

    profile = get_dialect_profile("sqlite")
    engine = build_engine(profile, {"path": str(db_path)})
    try:
        snapshot = await introspect_schema(engine)
        table_names = {t.name for t in snapshot.tables}
        assert {"customers", "orders", "active_orders"} <= table_names
        assert any(
            fk.from_table == "orders" and fk.to_table == "customers"
            for fk in snapshot.foreign_keys
        )

        reg = ColumnRegistry.from_snapshot(snapshot, "sqlite")
        assert reg.has_column("customers", "note") is True
        assert reg.has_column("customers", "nonexistent") is False
        assert reg.validate_columns("SELECT name, note FROM customers").is_valid is True
        assert reg.validate_columns("SELECT fake_col FROM customers").is_valid is False

        text = snapshot.format_prompt_text()
        assert "TABLE customers" in text
        assert "Foreign Keys:" in text
        assert "orders.customer_id -> customers.id" in text
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_engine_pool_and_ping_lifecycle(tmp_path: Path) -> None:
    db_path = tmp_path / "pool.db"
    _make_sample_sqlite(db_path)
    profile = get_dialect_profile("sqlite")

    ok, err = await probe_engine_connection(profile, {"path": str(db_path)})
    assert ok is True
    assert err is None

    e1 = get_or_create_engine("p1", profile, {"path": str(db_path)})
    e2 = get_or_create_engine("p1", profile, {"path": str(db_path)})
    assert e1 is e2
    await dispose_engine("p1")
    e3 = get_or_create_engine("p1", profile, {"path": str(db_path)})
    assert e3 is not e1
    await dispose_all_engines()


@pytest.mark.asyncio
async def test_sqlite_missing_file_fails_cleanly(tmp_path: Path) -> None:
    profile = get_dialect_profile("sqlite")
    ok, err = await probe_engine_connection(profile, {"path": str(tmp_path / "missing.db")})
    assert ok is False
    assert err and "missing.db" in err


def test_secret_scrubbing_and_non_retryable_classification() -> None:
    raw = "mysql://reader:s3cr3tPass@db.host:3306/app failed with PWD=otherSecret;"
    scrubbed = scrub_secrets(raw, ("s3cr3tPass", "otherSecret"))
    assert "s3cr3tPass" not in scrubbed
    assert "otherSecret" not in scrubbed
    assert "***" in scrubbed

    assert is_non_retryable_db_error(RuntimeError("Access denied for user 'ro'")) is True
    assert is_non_retryable_db_error(ConnectionRefusedError("refused")) is True
    assert is_non_retryable_db_error(RuntimeError("Unknown column 'foo'")) is False


@pytest.mark.asyncio
async def test_retriever_does_not_retry_auth_or_connection_errors() -> None:
    calls = 0

    async def failing_runner(sql: str, **kwargs):
        nonlocal calls
        calls += 1
        raise RuntimeError("Access denied for user 'ro' with password 'supersecret'")

    ctx = DatabaseContext(
        db_id="authfail",
        profile=get_dialect_profile("sqlite"),
        run=failing_runner,
        policy=DatabasePolicy(allow_value_sampling=False),
        qdrant_document_id=schema_document_id_for("authfail"),
        schema_fetcher=AsyncMock(return_value="CREATE TABLE items (id INT, name TEXT);"),
    )
    router = AsyncMock()
    router.chat = AsyncMock(return_value="SELECT id FROM items LIMIT 5")

    retriever = SQLRetriever(router=router, context=ctx)
    result = await retriever.retrieve("list items")

    assert result == []
    assert calls == 1  # Never retried!
    assert retriever.last_query_status == "failed"
    assert retriever.last_infra_error is not None
    assert "Access denied" in retriever.last_infra_error
