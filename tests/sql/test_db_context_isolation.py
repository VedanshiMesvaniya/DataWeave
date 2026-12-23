"""Tests verifying per-db_id isolation across SQLRetriever, value, schema, and chat caches."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock

import aiosqlite
import pytest

from src.core.query_cache import RetrievalCache
from src.sql.context import DatabaseContext, DatabasePolicy, schema_document_id_for
from src.sql.dialects import get_dialect_profile
from src.sql.grounding.values import EntityValueResolver
from src.sql.retriever import SQLRetriever


def _make_sqlite_db(path: Path, item_name: str) -> None:
    con = sqlite3.connect(path)
    con.executescript(
        f"""
        CREATE TABLE items (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL
        );
        INSERT INTO items (id, name) VALUES (1, '{item_name}');
        """
    )
    con.commit()
    con.close()


def _sqlite_context(db_id: str, db_path: Path, *, allow_sampling: bool = True) -> DatabaseContext:
    async def runner(sql: str, max_rows: int = 1000, timeout_seconds: float | None = None):
        async with aiosqlite.connect(db_path) as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(sql) as cursor:
                rows = await cursor.fetchmany(max_rows)
                return [dict(r) for r in rows]

    return DatabaseContext(
        db_id=db_id,
        profile=get_dialect_profile("sqlite"),
        run=runner,
        policy=DatabasePolicy(
            allow_value_sampling=allow_sampling,
            include_erp_rules=False,
            strict_functions=False,
        ),
        qdrant_document_id=schema_document_id_for(db_id),
    )


@pytest.mark.asyncio
async def test_two_databases_same_question_return_distinct_results(tmp_path: Path) -> None:
    db_a = tmp_path / "alpha.db"
    db_b = tmp_path / "beta.db"
    _make_sqlite_db(db_a, "AlphaWidget")
    _make_sqlite_db(db_b, "BetaGadget")

    router = AsyncMock()
    router.chat = AsyncMock(return_value="SELECT name AS item_name FROM items LIMIT 10")

    ctx_a = _sqlite_context("alpha", db_a)
    ctx_b = _sqlite_context("beta", db_b)

    ret_a = SQLRetriever(router=router, context=ctx_a)
    ret_b = SQLRetriever(router=router, context=ctx_b)

    res_a = await ret_a.retrieve("list items")
    res_b = await ret_b.retrieve("list items")

    assert len(res_a) == 1 and "AlphaWidget" in res_a[0].chunk.content
    assert len(res_b) == 1 and "BetaGadget" in res_b[0].chunk.content
    assert "BetaGadget" not in res_a[0].chunk.content
    assert "AlphaWidget" not in res_b[0].chunk.content

    # Clearing one DB does not evict the other DB's schema or value cache.
    SQLRetriever.clear_result_cache("alpha")
    assert "alpha" not in SQLRetriever._full_schema_caches
    assert "beta" in SQLRetriever._full_schema_caches
    assert "alpha" not in EntityValueResolver._value_caches
    assert "beta" in EntityValueResolver._value_caches


@pytest.mark.asyncio
async def test_value_sampling_disabled_skips_db_sampling(tmp_path: Path) -> None:
    db_path = tmp_path / "nosample.db"
    _make_sqlite_db(db_path, "SecretCorp")

    calls: list[str] = []

    async def runner(sql: str, max_rows: int = 1000, timeout_seconds: float | None = None):
        calls.append(sql)
        async with aiosqlite.connect(db_path) as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(sql) as cursor:
                rows = await cursor.fetchmany(max_rows)
                return [dict(r) for r in rows]

    ctx = DatabaseContext(
        db_id="nosample",
        profile=get_dialect_profile("sqlite"),
        run=runner,
        policy=DatabasePolicy(allow_value_sampling=False),
        qdrant_document_id=schema_document_id_for("nosample"),
    )
    router = AsyncMock()
    router.chat = AsyncMock(return_value="SELECT name FROM items LIMIT 10")
    ret = SQLRetriever(router=router, context=ctx)
    await ret.retrieve("show SecretCorp items")

    assert not any("SELECT DISTINCT" in c for c in calls)


def test_retrieval_cache_isolated_by_db_id() -> None:
    cache = RetrievalCache()
    cache.set("c1", "total revenue", db_id="db_a", vector_chunks=[], sql_chunks=[], sql_infra_error=False)
    cache.set("c1", "total revenue", db_id="db_b", vector_chunks=[], sql_chunks=[], sql_infra_error=True)

    entry_a = cache.get("c1", "total revenue", db_id="db_a")
    entry_b = cache.get("c1", "total revenue", db_id="db_b")
    assert entry_a is not None and entry_a.sql_infra_error is False
    assert entry_b is not None and entry_b.sql_infra_error is True

    cache.invalidate_db("db_a")
    assert cache.get("c1", "total revenue", db_id="db_a") is None
    assert cache.get("c1", "total revenue", db_id="db_b") is not None


def test_schema_document_id_naming() -> None:
    assert schema_document_id_for("default") == "live_db_schema"
    assert schema_document_id_for("sales") == "live_db_schema:sales"
