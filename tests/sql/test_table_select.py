"""Tests for whole-table schema selection on oversized schemas."""

from __future__ import annotations

import logging

import pytest

from src.sql.table_select import parse_schema_blocks, select_relevant_tables


def _big_schema(table_count: int = 30, cols_per_table: int = 20) -> str:
    parts = []
    for i in range(table_count):
        name = "invoices" if i == 25 else ("customers" if i == 26 else f"misc_table_{i:02d}")
        cols = [f"  col_{j} varchar(100)" for j in range(cols_per_table)]
        if name == "invoices":
            cols.append("  customer_id int")
        parts.append(f"TABLE {name}\n" + "\n".join(cols))
    fks = "Foreign Keys:\n  invoices.customer_id -> customers.col_0"
    return "\n\n".join(parts) + "\n\n" + fks


@pytest.mark.asyncio
async def test_small_schema_returned_unchanged() -> None:
    schema = "TABLE users\n  id int\n  name text"
    out = await select_relevant_tables(schema, "list users", max_chars=30000)
    assert out == schema


@pytest.mark.asyncio
async def test_large_schema_selects_whole_tables_expands_fk_and_logs_omitted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    schema = _big_schema()
    blocks, fk_graph, _ = parse_schema_blocks(schema)
    assert "invoices" in blocks and "customers" in fk_graph["invoices"]

    with caplog.at_level(logging.WARNING, logger="src.sql.table_select"):
        out = await select_relevant_tables(
            schema,
            "show total invoices per customer",
            max_chars=2500,
        )

    assert len(out) <= 2500
    assert "TABLE invoices" in out
    assert "TABLE customers" in out
    # Whole-table guarantee: never cut mid-table
    assert "  col_19 varchar(100)" in out
    assert "invoices.customer_id -> customers.col_0" in out
    assert any("omitted" in rec.message for rec in caplog.records)
