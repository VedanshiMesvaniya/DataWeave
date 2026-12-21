"""Entity/value resolver — grounds NL2SQL generation in the DB's actual data."""

from __future__ import annotations

import logging
import re

from src.sql.dialects import SQLDialectProfile
from src.sql.executor import run_readonly_query
from src.sql.safety.columns import ColumnRegistry

logger = logging.getLogger(__name__)

_ENTITY_COLUMN_HINTS = (
    "name", "title", "label", "category", "categories", "type", "status",
    "brand", "city", "state", "country", "region", "segment", "department",
    "industry", "tag", "class", "group", "code", "gender", "grade",
)

_EXCLUDE_COLUMN_HINTS = (
    "_id", "id_", "_at", "_date", "_time", "amount", "price", "rate",
    "qty", "quantity", "count", "total", "percent", "ratio", "number",
    "phone", "email", "url", "password", "token", "hash", "lat", "lng",
    "latitude", "longitude", "created", "updated", "deleted",
)

_MAX_COLUMNS_SAMPLED = 60
_MAX_VALUES_PER_COLUMN = 500
_MAX_MATCHED_LINES = 25
_MAX_VALUES_PER_MATCHED_LINE = 8

_STOPWORDS = frozenset({
    "the", "a", "an", "of", "to", "in", "on", "for", "and", "or", "is",
    "are", "was", "were", "be", "by", "as", "at", "no", "not", "with",
    "from", "how", "what", "which", "who", "show", "list", "give", "get",
    "find", "me", "us", "total", "count", "sum", "average", "top", "many",
    "much", "most", "least", "per", "this", "that", "all", "each", "my",
    "our", "your", "does", "did", "has", "have", "had",
})


def _is_entity_column(column_name: str) -> bool:
    name = column_name.lower()
    if any(bad in name for bad in _EXCLUDE_COLUMN_HINTS):
        return False
    return any(hint in name for hint in _ENTITY_COLUMN_HINTS)


def _quote_identifier(dialect_key: str, identifier: str) -> str:
    """Quote a table/column name for the target engine."""
    if dialect_key == "mysql":
        return "`" + identifier.replace("`", "``") + "`"
    return '"' + identifier.replace('"', '""') + '"'


class EntityValueResolver:
    """Samples and caches real column values, then grounds a question
    against them."""

    _value_cache: dict[tuple[str, str], list[str]] | None = None

    def __init__(self, registry: ColumnRegistry | None, dialect: SQLDialectProfile) -> None:
        self._registry = registry
        self._dialect = dialect

    @classmethod
    def clear_cache(cls) -> None:
        """Drop sampled values."""
        cls._value_cache = None

    def _candidate_columns(self) -> list[tuple[str, str]]:
        if self._registry is None:
            return []
        candidates: list[tuple[str, str]] = []
        for table, cols in self._registry.tables_original().items():
            for col in cols:
                if _is_entity_column(col):
                    candidates.append((table, col))
                if len(candidates) >= _MAX_COLUMNS_SAMPLED:
                    return candidates
        return candidates

    async def _ensure_values_loaded(self) -> None:
        if EntityValueResolver._value_cache is not None:
            return
        cache: dict[tuple[str, str], list[str]] = {}
        for table, col in self._candidate_columns():
            try:
                q_table = _quote_identifier(self._dialect.key, table)
                q_col = _quote_identifier(self._dialect.key, col)
                sql = (
                    f"SELECT DISTINCT {q_col} AS v FROM {q_table} "
                    f"WHERE {q_col} IS NOT NULL"
                )
                rows = await run_readonly_query(sql, max_rows=_MAX_VALUES_PER_COLUMN)
                values = sorted({
                    str(r["v"]).strip()
                    for r in rows
                    if r.get("v") is not None and str(r["v"]).strip()
                })
                if values:
                    cache[(table, col)] = values
            except Exception as e:
                logger.debug("Skipping value sample for %s.%s: %s", table, col, e)
        EntityValueResolver._value_cache = cache
        logger.info(
            "EntityValueResolver sampled %d text column(s) for value grounding.",
            len(cache),
        )

    async def resolve(self, query: str) -> str:
        """Return a prompt-ready block of real DB values that match the question."""
        if self._registry is None:
            return ""
        await self._ensure_values_loaded()
        cache = EntityValueResolver._value_cache or {}
        if not cache:
            return ""

        query_lower = query.lower()
        tokens = [
            w for w in re.findall(r"[a-z0-9]+", query_lower)
            if len(w) >= 3 and w not in _STOPWORDS
        ]
        if not tokens:
            return ""

        lines: list[str] = []
        for (table, col), values in cache.items():
            matched = [v for v in values if any(tok in v.lower() for tok in tokens)]
            if not matched:
                continue
            shown = matched[:_MAX_VALUES_PER_MATCHED_LINE]
            quoted = ", ".join(f'"{v}"' for v in shown)
            more = (
                f" (+{len(matched) - len(shown)} more matching value(s))"
                if len(matched) > len(shown)
                else ""
            )
            lines.append(f"- {table}.{col}: {quoted}{more}")
            if len(lines) >= _MAX_MATCHED_LINES:
                break

        return "\n".join(lines)
