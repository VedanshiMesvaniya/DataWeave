"""Database identity and execution context for multi-dialect Text-to-SQL."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from src.core.config import CONFIG_DIR, settings
from src.sql.dialects import SQLDialectProfile, get_dialect_profile
from src.sql.executor import run_readonly_query

DEFAULT_DB_ID = "default"
DEFAULT_SCHEMA_DOCUMENT_ID = "live_db_schema"

QueryRunner = Callable[..., Awaitable[list[dict[str, Any]]]]


@dataclass(frozen=True)
class DatabasePolicy:
    """Per-database prompt and safety policy flags."""

    allow_value_sampling: bool = True
    include_erp_rules: bool = True
    strict_functions: bool = False


@dataclass(frozen=True)
class DatabaseContext:
    """All runtime dependencies and isolation boundaries for one database."""

    db_id: str
    profile: SQLDialectProfile
    run: QueryRunner
    knowledge_dir: Path | None = None
    policy: DatabasePolicy = field(default_factory=DatabasePolicy)
    qdrant_document_id: str = DEFAULT_SCHEMA_DOCUMENT_ID
    schema_fetcher: Callable[[], Awaitable[str]] | None = None
    table_splitter: Callable[[], Awaitable[dict[str, str]]] | None = None


def schema_document_id_for(db_id: str) -> str:
    """Return the Qdrant document_id used to store schema vectors for db_id."""
    if db_id == DEFAULT_DB_ID:
        return DEFAULT_SCHEMA_DOCUMENT_ID
    return f"{DEFAULT_SCHEMA_DOCUMENT_ID}:{db_id}"


def build_default_context() -> DatabaseContext:
    """Construct the context representing the existing .env database."""
    return DatabaseContext(
        db_id=DEFAULT_DB_ID,
        profile=get_dialect_profile(settings.db_engine),
        run=run_readonly_query,
        knowledge_dir=CONFIG_DIR,
        policy=DatabasePolicy(
            allow_value_sampling=True,
            include_erp_rules=True,
            strict_functions=False,
        ),
        qdrant_document_id=DEFAULT_SCHEMA_DOCUMENT_ID,
    )
