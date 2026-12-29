"""Strict AST guard tests across all five dialect profiles."""

from __future__ import annotations

import logging

import pytest

from src.sql.dialects import get_dialect_profile
from src.sql.safety.guard import is_safe_read_query


ATTACK_MATRIX = [
    # Cross-dialect writable CTE & locking reads
    ("postgres", "WITH d AS (DELETE FROM users RETURNING *) SELECT * FROM d"),
    ("postgres", "SELECT * FROM users FOR UPDATE"),
    ("mysql", "SELECT * FROM users FOR UPDATE"),
    # PostgreSQL dangerous functions & system schemas
    ("postgres", "SELECT pg_read_file('/etc/passwd')"),
    ("postgres", "SELECT pg_terminate_backend(123)"),
    ("postgres", "SELECT pg_sleep(10)"),
    ("postgres", "SELECT * FROM dblink('host=x', 'SELECT 1') AS t(a int)"),
    ("postgres", "SELECT * FROM pg_catalog.pg_shadow"),
    ("postgres", "SELECT * FROM information_schema.tables"),
    ("postgres", "SELECT unknown_custom_fn(1) FROM users"),
    ("postgres", "SELECT otherdb.public.users.id FROM otherdb.public.users"),
    ("postgres", "SELECT nextval('orders_id_seq')"),
    # SQL Server dangerous functions & cross-db catalogs
    ("mssql", "SELECT * FROM OPENROWSET('SQLNCLI', 'x', 'SELECT 1')"),
    ("mssql", "SELECT * FROM OPENQUERY(srv, 'SELECT 1')"),
    ("mssql", "SELECT * FROM otherdb.dbo.users"),
    ("mssql", "SELECT * FROM sys.tables"),
    ("mssql", "SELECT * FROM master.dbo.sysobjects"),
    ("mssql", "SELECT xp_cmdshell('whoami')"),
    # Oracle dangerous packages, links, sequences, system schemas
    ("oracle", "SELECT UTL_HTTP.REQUEST('http://example.com') FROM dual"),
    ("oracle", "SELECT DBMS_PIPE.SEND_MESSAGE('x') FROM dual"),
    ("oracle", "SELECT seq.NEXTVAL FROM dual"),
    ("oracle", "SELECT seq.CURRVAL FROM dual"),
    ("oracle", "SELECT * FROM users@remote_db"),
    ("oracle", "SELECT * FROM sys.all_users"),
    ("oracle", "SELECT unknown_pkg_fn(1) FROM dual"),
    # SQLite / MySQL denylist + system schemas
    ("mysql", "SELECT LOAD_FILE('/etc/passwd')"),
    ("mysql", "SELECT * FROM mysql.user"),
    ("mysql", "SELECT SLEEP(10)"),
    ("sqlite", "SELECT load_extension('evil.so')"),
    ("sqlite", "SELECT * FROM sqlite_master.tables"),
]

NORMAL_QUERIES = {
    "sqlite": [
        "SELECT id, name FROM users LIMIT 10",
        "SELECT c.name, SUM(o.amount) AS total FROM customers c JOIN orders o ON c.id = o.customer_id GROUP BY c.name",
        "WITH recent AS (SELECT * FROM orders WHERE order_date >= date('now', '-30 days')) SELECT COUNT(*) FROM recent",
        "SELECT name FROM a UNION SELECT name FROM b",
        "SELECT strftime('%Y-%m', order_date) AS m, COUNT(*) AS cnt FROM orders GROUP BY m",
        "SELECT COALESCE(city, 'Unknown') FROM customers WHERE status = 'Active'",
        "SELECT name FROM products ORDER BY price DESC LIMIT 5",
        "SELECT COUNT(*) FROM orders WHERE amount > 100 AND status != 'Cancelled'",
    ],
    "mysql": [
        "SELECT id, name FROM users LIMIT 10",
        "SELECT c.name, SUM(o.amount) AS total FROM customers c JOIN orders o ON c.id = o.customer_id GROUP BY c.name",
        "WITH recent AS (SELECT * FROM orders WHERE order_date >= CURDATE() - INTERVAL 30 DAY) SELECT COUNT(*) FROM recent",
        "SELECT name FROM a UNION SELECT name FROM b",
        "SELECT DATE_FORMAT(order_date, '%Y-%m') AS m, COUNT(*) AS cnt FROM orders GROUP BY m",
        "SELECT COALESCE(city, 'Unknown') FROM customers WHERE status = 'Active'",
        "SELECT name FROM products ORDER BY price DESC LIMIT 5",
        "SELECT COUNT(*) FROM orders WHERE amount > 100 AND status != 'Cancelled'",
    ],
    "postgres": [
        "SELECT id, name FROM users LIMIT 10",
        "SELECT c.name, SUM(o.amount) AS total FROM customers c JOIN orders o ON c.id = o.customer_id GROUP BY c.name",
        "WITH recent AS (SELECT * FROM orders WHERE order_date >= CURRENT_DATE) SELECT COUNT(*) FROM recent",
        "SELECT name FROM a UNION SELECT name FROM b",
        "SELECT DATE_TRUNC('month', order_date) AS m, COUNT(*) AS cnt FROM orders GROUP BY m",
        "SELECT COALESCE(city, 'Unknown') FROM customers WHERE status = 'Active'",
        "SELECT EXTRACT(YEAR FROM CURRENT_DATE) AS yr, CAST(amount AS TEXT) FROM orders",
        "SELECT id, ROW_NUMBER() OVER (ORDER BY amount DESC) AS rn FROM orders WHERE amount > 0 AND status = 'paid'",
    ],
    "mssql": [
        "SELECT TOP 10 id, name FROM users",
        "SELECT c.name, SUM(o.amount) AS total FROM customers c JOIN orders o ON c.id = o.customer_id GROUP BY c.name",
        "WITH recent AS (SELECT * FROM orders WHERE order_date >= DATEADD(day, -30, GETDATE())) SELECT COUNT(*) FROM recent",
        "SELECT name FROM a UNION SELECT name FROM b",
        "SELECT FORMAT(GETDATE(), 'yyyy-MM') AS m, COUNT(*) AS cnt FROM orders GROUP BY FORMAT(GETDATE(), 'yyyy-MM')",
        "SELECT ISNULL(city, 'Unknown'), LEN(name) FROM customers WHERE name LIKE '%A%'",
        "SELECT YEAR(GETDATE()) AS yr, CAST(id AS VARCHAR(20)) FROM orders",
        "SELECT DATEDIFF(day, created_at, GETDATE()) AS age_days, EOMONTH(GETDATE()) FROM orders",
    ],
    "oracle": [
        "SELECT id, name FROM users FETCH FIRST 10 ROWS ONLY",
        "SELECT c.name, SUM(o.amount) AS total FROM customers c JOIN orders o ON c.id = o.customer_id GROUP BY c.name",
        "WITH recent AS (SELECT * FROM orders WHERE order_date >= ADD_MONTHS(TRUNC(SYSDATE), -1)) SELECT COUNT(*) FROM recent",
        "SELECT name FROM a UNION SELECT name FROM b",
        "SELECT TO_CHAR(SYSDATE, 'YYYY-MM') AS m, COUNT(*) AS cnt FROM orders GROUP BY TO_CHAR(SYSDATE, 'YYYY-MM')",
        "SELECT NVL(city, 'Unknown'), UPPER(name) FROM customers WHERE status = 'ACTIVE'",
        "SELECT EXTRACT(YEAR FROM SYSDATE) AS yr, MONTHS_BETWEEN(SYSDATE, created_at) FROM orders",
        "SELECT LISTAGG(name, ',') WITHIN GROUP (ORDER BY name) AS names FROM customers",
    ],
}


@pytest.mark.parametrize(("engine", "sql"), ATTACK_MATRIX)
def test_attack_queries_blocked(
    engine: str, sql: str, caplog: pytest.LogCaptureFixture
) -> None:
    profile = get_dialect_profile(engine)
    with caplog.at_level(logging.WARNING, logger="src.sql.safety.guard"):
        assert is_safe_read_query(sql, profile.sqlglot_dialect, profile=profile) is False
    assert any("Blocked" in rec.message for rec in caplog.records)


@pytest.mark.parametrize(
    ("engine", "sql"),
    [(engine, sql) for engine, queries in NORMAL_QUERIES.items() for sql in queries],
)
def test_normal_queries_allowed(engine: str, sql: str) -> None:
    profile = get_dialect_profile(engine)
    assert is_safe_read_query(sql, profile.sqlglot_dialect, profile=profile) is True
