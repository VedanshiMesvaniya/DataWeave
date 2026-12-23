"""Regression tests for Step 1 safety, row-limit, and column-parser fixes."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.core import config
from src.sql import executor
from src.sql.safety.columns import ColumnRegistry
from src.sql.safety.guard import is_safe_read_query
from src.sql.safety.rewrite import enforce_row_limit


class TestGuardStructuralFixes:
    """Block writable CTEs, locks, and system schema reads across dialects."""

    def test_blocks_writable_cte_sqlite_and_postgres(self) -> None:
        sql = "WITH d AS (DELETE FROM users RETURNING *) SELECT * FROM d"
        assert not is_safe_read_query(sql, "sqlite")
        assert not is_safe_read_query(sql, "postgres")

    def test_blocks_for_update_lock(self) -> None:
        assert not is_safe_read_query("SELECT * FROM users FOR UPDATE", "postgres")
        assert not is_safe_read_query("SELECT * FROM users FOR UPDATE", "mysql")

    def test_blocks_system_schemas(self) -> None:
        assert not is_safe_read_query("SELECT * FROM mysql.user", "mysql")
        assert not is_safe_read_query("SELECT * FROM pg_catalog.pg_tables", "postgres")
        assert not is_safe_read_query("SELECT * FROM information_schema.tables", "mysql")

    def test_allows_normal_select_and_cte(self) -> None:
        assert is_safe_read_query("SELECT id, name FROM users WHERE id = 1", "sqlite")
        assert is_safe_read_query(
            "WITH active AS (SELECT id FROM users WHERE active = 1) SELECT * FROM active",
            "postgres",
        )


class TestRowLimitRewrite:
    """Ensure negative, zero, oversized, and FETCH limits are clamped to row_cap."""

    def test_sqlite_negative_limit_clamped(self) -> None:
        out = enforce_row_limit("SELECT * FROM t LIMIT -1", "sqlite", 25)
        assert "LIMIT 25" in out.upper()
        assert "-1" not in out

    def test_sqlite_zero_limit_clamped(self) -> None:
        out = enforce_row_limit("SELECT * FROM t LIMIT 0", "sqlite", 25)
        assert "LIMIT 25" in out.upper()

    def test_postgres_fetch_next_clamped(self) -> None:
        out = enforce_row_limit("SELECT * FROM t FETCH NEXT 100000 ROWS ONLY", "postgres", 50)
        assert "100000" not in out
        assert "50" in out

    def test_oracle_fetch_first_clamped(self) -> None:
        out = enforce_row_limit("SELECT * FROM t FETCH FIRST 100000 ROWS ONLY", "oracle", 40)
        assert "100000" not in out
        assert "40" in out

    @pytest.mark.asyncio
    async def test_executor_fetchmany_enforces_cap(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db_path = tmp_path / "cap.db"
        con = sqlite3.connect(db_path)
        con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        con.executemany("INSERT INTO items (name) VALUES (?)", [(f"item-{i}",) for i in range(10)])
        con.commit()
        con.close()

        monkeypatch.setattr(config.settings, "db_engine", "sqlite", raising=False)
        monkeypatch.setattr(executor, "DB_PATH", db_path)

        rows = await executor.run_readonly_query("SELECT * FROM items LIMIT -1", max_rows=3)
        assert len(rows) == 3


class TestColumnRegistryFixes:
    """Ensure SQLite DDL with parens and non-MySQL dialects parse completely."""

    def test_sqlite_varchar_with_parens_keeps_trailing_columns(self) -> None:
        ddl = (
            "CREATE TABLE users (\n"
            "  id INTEGER PRIMARY KEY,\n"
            "  name VARCHAR(255) NOT NULL,\n"
            "  balance DECIMAL(10, 2) CHECK (balance >= 0),\n"
            "  email TEXT,\n"
            "  age INTEGER\n"
            ")\n\n"
            "CREATE TABLE orders (id INT, user_id INT, total REAL)"
        )
        reg = ColumnRegistry(ddl, "sqlite")
        assert reg.has_column("users", "email")
        assert reg.has_column("users", "age")
        assert reg.has_column("users", "balance")
        assert reg.has_column("orders", "total")

    def test_postgres_compact_schema_parses(self) -> None:
        schema = "TABLE users\n  id integer\n  name text\n  email varchar\n"
        reg = ColumnRegistry(schema, "postgres")
        assert reg.has_column("users", "email")
        assert not reg.has_column("users", "missing_col")
