"""SQL safety AST validation and result-shape guards."""

from __future__ import annotations

import logging
from typing import Any

import sqlglot
from sqlglot import exp

logger = logging.getLogger(__name__)


class UnsafeQueryError(Exception):
    """Raised when sqlglot rejects a query (e.g. not a SELECT). Never retried."""


_DANGEROUS_FUNCTIONS = frozenset({
    "load_file", "loadfile",
    "sys_eval", "sys_exec", "sys_get",
    "lo_import", "lo_export",
    "benchmark",
    "sleep",
    "get_lock", "release_lock",
    "release_all_locks",
    "is_free_lock", "is_used_lock",
})


def _is_all_null(rows: list[dict[str, Any]]) -> bool:
    """True for a single row whose every column is NULL."""
    return len(rows) == 1 and all(v is None for v in rows[0].values())


def _is_aggregate_over_zero_rows(sql: str, rows: list[dict[str, Any]], dialect: str) -> bool:
    """Confirm the query contains a top-level aggregate with no GROUP BY before
    collapsing an all-NULL single row to zero matches."""
    if not _is_all_null(rows):
        return False
    try:
        ast = sqlglot.parse_one(sql, read=dialect)
        has_agg = any(
            isinstance(n, (exp.Sum, exp.Avg, exp.Min, exp.Max, exp.AggFunc))
            for n in ast.find_all(exp.Func)
        )
        has_group = ast.find(exp.Group) is not None
        return has_agg and not has_group
    except Exception:
        return False


def _extract_table_names(sql: str, dialect: str) -> list[str]:
    try:
        ast = sqlglot.parse_one(sql, read=dialect)
        return sorted({t.name for t in ast.find_all(exp.Table)})
    except Exception:
        return []


_FORBIDDEN_NODE_TYPES = tuple(
    cls
    for name in (
        "Insert",
        "Update",
        "Delete",
        "Merge",
        "Create",
        "Drop",
        "Alter",
        "Command",
        "Transaction",
        "Commit",
        "Rollback",
        "Grant",
        "Revoke",
        "Copy",
        "Pragma",
        "Set",
        "Use",
        "Show",
        "Describe",
        "Lock",
        "Into",
    )
    if (cls := getattr(exp, name, None)) is not None
)

_DEFAULT_SYSTEM_SCHEMAS = frozenset({
    "mysql",
    "information_schema",
    "performance_schema",
    "sys",
    "pg_catalog",
    "pg_toast",
})


def is_safe_read_query(sql: str, sqlglot_dialect: str) -> bool:
    """Parse the AST and confirm it's a single, side-effect-free read SELECT
    or UNION of SELECTs."""
    try:
        statements = [s for s in sqlglot.parse(sql, read=sqlglot_dialect) if s is not None]
    except Exception as e:
        logger.error(f"sqlglot rejected query '{sql}': {e}")
        return False

    if len(statements) != 1:
        logger.warning("Blocked multi-statement / stacked SQL: %s", sql)
        return False

    ast = statements[0]
    if not isinstance(ast, (exp.Select, exp.Union)):
        return False

    # Reject mutating, DDL, command, transaction, lock, and INTO nodes anywhere
    # in the AST (including inside CTEs, subqueries, and UNION branches).
    for node in ast.walk():
        if isinstance(node, _FORBIDDEN_NODE_TYPES):
            logger.warning("Blocked forbidden AST node %s in SQL: %s", type(node).__name__, sql)
            return False

    for sel_node in ast.find_all(exp.Select):
        if sel_node.args.get("into") is not None:
            logger.warning("Blocked SELECT ... INTO (file/variable write): %s", sql)
            return False
        if sel_node.args.get("locks"):
            logger.warning("Blocked locking SELECT clause in SQL: %s", sql)
            return False

    # Block reads against known internal system schemas.
    for table in ast.find_all(exp.Table):
        schema_name = (table.db or "").lower().strip()
        if schema_name in _DEFAULT_SYSTEM_SCHEMAS:
            logger.warning("Blocked system schema '%s' access in SQL: %s", schema_name, sql)
            return False

    for anon in ast.find_all(exp.Anonymous):
        fname = anon.this or ""
        if isinstance(fname, str) and fname.lower() in _DANGEROUS_FUNCTIONS:
            logger.warning("Blocked dangerous function '%s' in SQL: %s", fname, sql)
            return False
    for func in ast.find_all(exp.Func):
        fname = func.sql_name() if hasattr(func, "sql_name") else getattr(func, "key", "")
        if isinstance(fname, str) and fname.lower() in _DANGEROUS_FUNCTIONS:
            logger.warning("Blocked dangerous function '%s' in SQL: %s", fname, sql)
            return False

    return True
