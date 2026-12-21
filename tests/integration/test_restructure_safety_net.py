"""Safety-net regression tests created in Step 0 before restructuring.

Verifies:
1. FastAPI route list, endpoint order, and OpenAPI request/response shapes.
2. SQL business glossary, column glossary, and table relationships load non-empty.
3. Exact prompt, SQL execution, and result markdown for 10 sample questions.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.core import config
from src.sql import executor as db_client
from src.main import app
from src.sql.retriever import (
    SQLRetriever,
    _get_raw_column_glossary,
    _load_glossary_lines,
    _load_relationships,
)

SNAPSHOT_DIR = Path(__file__).resolve().parents[1] / "snapshots"


def _setup_sample_sqlite(db_path: Path) -> None:
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            city TEXT NOT NULL,
            status TEXT NOT NULL,
            deleted_at TEXT
        );
        CREATE TABLE products (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            price REAL NOT NULL,
            deleted_at TEXT
        );
        CREATE TABLE financial_year (
            id INTEGER PRIMARY KEY,
            fyear TEXT NOT NULL,
            current_year TEXT NOT NULL
        );
        CREATE TABLE sales_orders (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL,
            order_date TEXT NOT NULL,
            total_amount REAL NOT NULL,
            deleted_at TEXT,
            FOREIGN KEY (customer_id) REFERENCES customers(id)
        );
        CREATE TABLE sales_order_products (
            id INTEGER PRIMARY KEY,
            sales_order_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            qty INTEGER NOT NULL,
            rate REAL NOT NULL,
            deleted_at TEXT,
            FOREIGN KEY (sales_order_id) REFERENCES sales_orders(id),
            FOREIGN KEY (product_id) REFERENCES products(id)
        );

        INSERT INTO customers (id, name, city, status, deleted_at) VALUES
            (1, 'Acme Corp', 'Mumbai', 'Active', NULL),
            (2, 'Globex Ltd', 'Delhi', 'Active', NULL),
            (3, 'Initech', 'Pune', 'Inactive', NULL);

        INSERT INTO products (id, name, category, price, deleted_at) VALUES
            (1, 'Edge Router X1', 'Electronics', 500.0, NULL),
            (2, 'Optical Sensor Pro', 'Electronics', 250.0, NULL),
            (3, 'Steel Bracket', 'Hardware', 50.0, NULL);

        INSERT INTO financial_year (id, fyear, current_year) VALUES
            (1, '2024-2025', 'N'),
            (2, '2025-2026', 'Y');

        INSERT INTO sales_orders (id, customer_id, order_date, total_amount, deleted_at) VALUES
            (101, 1, '2025-02-10', 1500.0, NULL),
            (102, 2, '2025-04-15', 750.0, NULL),
            (103, 1, '2025-06-20', 500.0, NULL);

        INSERT INTO sales_order_products (id, sales_order_id, product_id, qty, rate, deleted_at) VALUES
            (1, 101, 1, 2, 500.0, NULL),
            (2, 101, 2, 2, 250.0, NULL),
            (3, 102, 2, 3, 250.0, NULL),
            (4, 103, 1, 1, 500.0, NULL);
        """
    )
    con.commit()
    con.close()


# Error schemas that FastAPI writes itself. They change between FastAPI releases.
_LIBRARY_SCHEMAS = {"HTTPValidationError", "ValidationError"}


def _normalize(node):
    """Write upload fields one way, since FastAPI releases describe them differently."""
    if isinstance(node, list):
        return [_normalize(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: _normalize(value) for key, value in node.items()}
    if out.get("type") == "string" and (
        "contentMediaType" in out or out.get("format") == "binary"
    ):
        out.pop("contentMediaType", None)
        out["format"] = "binary"
    return out


def _app_schemas(schemas: dict) -> dict:
    return _normalize(
        {name: body for name, body in schemas.items() if name not in _LIBRARY_SCHEMAS}
    )


def test_openapi_routes_and_shapes_match_snapshot() -> None:
    expected = json.loads((SNAPSHOT_DIR / "openapi_routes.json").read_text(encoding="utf-8"))
    schema = app.openapi()
    ordered_endpoints = [
        [path, method]
        for path, ops in schema.get("paths", {}).items()
        for method in ops.keys()
    ]
    # Routes outside the API schema (docs, static files, web page). API routes are
    # left out here because FastAPI releases list them differently in app.routes.
    api_paths = set(expected["paths"])
    actual_other = {getattr(r, "path", None) for r in app.routes} - api_paths - {None}
    expected_other = {r["path"] for r in expected["routes"]} - api_paths - {None}

    assert ordered_endpoints == expected["ordered_endpoints"]
    assert actual_other == expected_other
    assert _normalize(schema.get("paths", {})) == _normalize(expected["paths"])
    assert _app_schemas(schema.get("components", {}).get("schemas", {})) == _app_schemas(
        expected["schemas"]
    )


def test_sql_glossary_and_relationships_not_empty() -> None:
    _load_glossary_lines.cache_clear()
    _get_raw_column_glossary.cache_clear()
    _load_relationships.cache_clear()

    assert len(_load_glossary_lines()) > 0
    assert len(_get_raw_column_glossary()) > 0
    assert len(_load_relationships().strip()) > 0


@pytest.mark.asyncio
async def test_10_sql_questions_match_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected_records = json.loads(
        (SNAPSHOT_DIR / "sql_10_questions.json").read_text(encoding="utf-8")
    )
    assert len(expected_records) == 10

    db_path = tmp_path / "sample_snapshot.db"
    _setup_sample_sqlite(db_path)
    monkeypatch.setattr(config.settings, "db_engine", "sqlite", raising=False)
    monkeypatch.setattr(db_client, "DB_PATH", db_path, raising=False)
    SQLRetriever.clear_result_cache()

    for expected in expected_records:
        captured_calls = []
        router = AsyncMock()
        canned_sql = expected["canned_sql"]

        async def fake_chat(task=None, messages=None, _sql=canned_sql, _cap=captured_calls, **kw):
            _cap.append({
                "task": task,
                "system_prompt": messages[0]["content"],
                "user_prompt": messages[1]["content"],
            })
            return _sql

        router.chat = fake_chat
        retriever = SQLRetriever(router=router)
        chunks = await retriever.retrieve(expected["question"])

        assert captured_calls == expected["llm_calls"]
        assert retriever.last_query_status == expected["status"]
        assert [c.chunk.content for c in chunks] == expected["result_contents"]
