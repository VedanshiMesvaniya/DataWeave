"""Registry of SQL dialect profiles for the Text-to-SQL retrieval layer."""

from __future__ import annotations

from src.sql.dialects.base import (
    COMMON_DANGEROUS_FUNCTIONS,
    FormField,
    SQLDialectProfile,
    quote_sql_identifier,
)
from src.sql.dialects.mssql import MSSQL_PROFILE
from src.sql.dialects.mysql import MYSQL_PROFILE
from src.sql.dialects.oracle import ORACLE_PROFILE
from src.sql.dialects.postgres import POSTGRES_PROFILE
from src.sql.dialects.sqlite import SQLITE_PROFILE

DIALECTS: dict[str, SQLDialectProfile] = {
    "sqlite": SQLITE_PROFILE,
    "mysql": MYSQL_PROFILE,
    "postgres": POSTGRES_PROFILE,
    "mssql": MSSQL_PROFILE,
    "oracle": ORACLE_PROFILE,
}


def get_dialect_profile(engine: str) -> SQLDialectProfile:
    """Look up the dialect profile for the configured engine.

    Raises:
        ValueError: If the engine isn't in DIALECTS (fails fast at startup-adjacent
            code paths rather than producing confusing downstream sqlglot errors).
    """
    try:
        return DIALECTS[engine]
    except KeyError:
        raise ValueError(
            f"Unsupported db_engine {engine!r}. Supported engines: {list(DIALECTS)}"
        ) from None


def get_enabled_profiles() -> list[SQLDialectProfile]:
    """Return dialect profiles that are enabled for saved database connections."""
    return [p for p in DIALECTS.values() if p.enabled]


__all__ = [
    "COMMON_DANGEROUS_FUNCTIONS",
    "DIALECTS",
    "FormField",
    "SQLDialectProfile",
    "get_dialect_profile",
    "get_enabled_profiles",
    "quote_sql_identifier",
]
