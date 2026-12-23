"""SQL row-limit and dialect-safe query rewriting."""

from __future__ import annotations

import logging

import sqlglot
from sqlglot import exp

logger = logging.getLogger(__name__)


def _parse_positive_int(node: exp.Expression | None) -> int | None:
    """Return a positive integer if node is a plain non-negative integer literal."""
    if node is None:
        return None
    if isinstance(node, exp.Neg):
        return None
    if isinstance(node, exp.Literal) and node.is_int:
        try:
            value = int(node.this)
            return value if value > 0 else None
        except (TypeError, ValueError):
            return None
    return None


def enforce_row_limit(sql: str, sqlglot_dialect: str, row_cap: int) -> str:
    """Parse SQL and guarantee a hard positive row cap <= ``row_cap``.

    Handles:
    - missing LIMIT/FETCH (injects ``LIMIT row_cap``)
    - ``exp.Limit`` including negative (``LIMIT -1``), zero, oversized, or
      non-literal expressions (replaced with ``row_cap``)
    - ``exp.Fetch`` (``FETCH FIRST/NEXT N ROWS ONLY``), clamping oversized,
      zero, negative, or non-literal counts to ``row_cap``
    """
    if row_cap <= 0:
        raise ValueError(f"row_cap must be positive, got {row_cap}")

    tree = sqlglot.parse_one(sql, read=sqlglot_dialect)

    if isinstance(tree, (exp.Select, exp.Union)):
        existing = tree.args.get("limit")
        if existing is None:
            tree.set("limit", exp.Limit(expression=exp.Literal.number(row_cap)))
        elif isinstance(existing, exp.Limit):
            parsed = _parse_positive_int(existing.expression)
            if parsed is None or parsed > row_cap:
                existing.set("expression", exp.Literal.number(row_cap))
        elif isinstance(existing, exp.Fetch):
            parsed = _parse_positive_int(existing.args.get("count"))
            if parsed is None or parsed > row_cap:
                existing.set("count", exp.Literal.number(row_cap))
        else:
            # Unknown limit AST shape: replace safely with explicit LIMIT row_cap.
            tree.set("limit", exp.Limit(expression=exp.Literal.number(row_cap)))

        return tree.sql(dialect=sqlglot_dialect)

    return sql
