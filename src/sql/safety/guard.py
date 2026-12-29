"""SQL safety AST validation and result-shape guards."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import sqlglot
from sqlglot import exp

if TYPE_CHECKING:
    from src.sql.dialects.base import SQLDialectProfile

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


_SEQUENCE_SIDE_EFFECT_COLUMNS = frozenset({"nextval", "currval"})


def is_safe_read_query(
    sql: str,
    sqlglot_dialect: str,
    profile: SQLDialectProfile | None = None,
) -> bool:
    """Parse the AST and confirm it's a single, side-effect-free read SELECT
    or UNION of SELECTs.

    When ``profile`` uses ``function_mode="allowlist"`` (PostgreSQL, SQL Server,
    Oracle), enforces strict rules:
      * unknown functions / anonymous calls not in ``profile.allowed_functions``
        are refused;
      * ``exp.Dot`` with a callable/anonymous RHS (e.g. ``UTL_HTTP.REQUEST(...)``)
        is refused;
      * tables with a cross-database ``catalog`` prefix are refused;
      * Oracle database links (``"@"`` in table name) are refused;
      * sequence pseudo-columns ``NEXTVAL`` / ``CURRVAL`` are refused.
    """
    try:
        statements = [s for s in sqlglot.parse(sql, read=sqlglot_dialect) if s is not None]
    except Exception as e:
        logger.error("sqlglot rejected query '%s' (%s): %s", sql, sqlglot_dialect, e)
        return False

    if len(statements) != 1:
        logger.warning("Blocked multi-statement / stacked SQL (%s): %s", sqlglot_dialect, sql)
        return False

    ast = statements[0]
    if not isinstance(ast, (exp.Select, exp.Union)):
        logger.warning("Blocked non-SELECT root node %s (%s): %s", type(ast).__name__, sqlglot_dialect, sql)
        return False

    # Reject mutating, DDL, command, transaction, lock, and INTO nodes anywhere
    # in the AST (including inside CTEs, subqueries, and UNION branches).
    for node in ast.walk():
        if isinstance(node, _FORBIDDEN_NODE_TYPES):
            logger.warning(
                "Blocked forbidden AST node %s (%s): %s",
                type(node).__name__,
                sqlglot_dialect,
                sql,
            )
            return False

    for sel_node in ast.find_all(exp.Select):
        if sel_node.args.get("into") is not None:
            logger.warning("Blocked SELECT ... INTO (%s): %s", sqlglot_dialect, sql)
            return False
        if sel_node.args.get("locks"):
            logger.warning("Blocked locking SELECT clause (%s): %s", sqlglot_dialect, sql)
            return False

    system_schemas = _DEFAULT_SYSTEM_SCHEMAS
    if profile is not None and profile.system_schemas:
        system_schemas = _DEFAULT_SYSTEM_SCHEMAS | {s.lower() for s in profile.system_schemas}

    strict_mode = profile is not None and profile.function_mode == "allowlist"

    # Block reads against known internal system schemas, cross-DB catalogs, and DB links.
    for table in ast.find_all(exp.Table):
        schema_name = (table.db or "").lower().strip()
        if schema_name in system_schemas:
            logger.warning(
                "Blocked system schema '%s' access (%s): %s",
                schema_name,
                sqlglot_dialect,
                sql,
            )
            return False
        if strict_mode:
            if (table.catalog or "").strip():
                logger.warning(
                    "Blocked cross-database catalog '%s' (%s): %s",
                    table.catalog,
                    sqlglot_dialect,
                    sql,
                )
                return False
            if "@" in (table.name or ""):
                logger.warning(
                    "Blocked remote database link table '%s' (%s): %s",
                    table.name,
                    sqlglot_dialect,
                    sql,
                )
                return False

    if strict_mode and profile is not None:
        allowed = {f.lower() for f in profile.allowed_functions}

        # Refuse package.function() calls (e.g. UTL_HTTP.REQUEST(...))
        for dot in ast.find_all(exp.Dot):
            if isinstance(dot.expression, (exp.Func, exp.Anonymous)):
                logger.warning(
                    "Blocked package/qualified callable '%s' (%s): %s",
                    dot.sql(dialect=sqlglot_dialect),
                    sqlglot_dialect,
                    sql,
                )
                return False

        # Refuse sequence NEXTVAL / CURRVAL side effects
        for col in ast.find_all(exp.Column):
            if (col.name or "").lower() in _SEQUENCE_SIDE_EFFECT_COLUMNS:
                logger.warning(
                    "Blocked sequence pseudo-column '%s' (%s): %s",
                    col.name,
                    sqlglot_dialect,
                    sql,
                )
                return False

        for anon in ast.find_all(exp.Anonymous):
            fname = anon.this if isinstance(anon.this, str) else ""
            if fname.lower() not in allowed:
                logger.warning(
                    "Blocked unapproved function '%s' (%s): %s",
                    fname,
                    sqlglot_dialect,
                    sql,
                )
                return False

        for func in ast.find_all(exp.Func):
            if isinstance(func, exp.Anonymous):
                continue
            fname = func.sql_name() if hasattr(func, "sql_name") else getattr(func, "key", "")
            if not isinstance(fname, str) or fname.lower() not in allowed:
                logger.warning(
                    "Blocked unapproved function '%s' (%s, node=%s): %s",
                    fname,
                    sqlglot_dialect,
                    type(func).__name__,
                    sql,
                )
                return False
        return True

    # Denylist mode (SQLite / MySQL)
    denied = _DANGEROUS_FUNCTIONS
    if profile is not None and profile.denied_functions:
        denied = _DANGEROUS_FUNCTIONS | {f.lower() for f in profile.denied_functions}

    for anon in ast.find_all(exp.Anonymous):
        fname = anon.this or ""
        if isinstance(fname, str) and fname.lower() in denied:
            logger.warning("Blocked dangerous function '%s' (%s): %s", fname, sqlglot_dialect, sql)
            return False
    for func in ast.find_all(exp.Func):
        fname = func.sql_name() if hasattr(func, "sql_name") else getattr(func, "key", "")
        if isinstance(fname, str) and fname.lower() in denied:
            logger.warning("Blocked dangerous function '%s' (%s): %s", fname, sqlglot_dialect, sql)
            return False

    return True
