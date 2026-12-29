"""Stage 12b — Text-to-SQL Retrieval.

Joins schema introspection, grounding, SQL generation, safety checks,
and read-only query execution behind the SQLRetriever facade.
"""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from typing import Any

from src.core.config import settings
from src.core.pipeline_metrics import log_event as _log_pipeline_event
from src.core.provider_client import ProviderRouter
from src.models.schemas import Chunk, ChunkType, DocumentType, RetrievedChunk
from src.sql.context import DEFAULT_DB_ID, DatabaseContext, build_default_context
from src.sql.dialects import get_dialect_profile
from src.sql.engine_factory import is_non_retryable_db_error, scrub_secrets
from src.sql.executor import run_readonly_query
from src.sql.generation import (
    _ABSTAIN_RE,
    _FENCE_RE,
    _OUTPUT_READABILITY_RULES,
    _SQL_START_RE,
    _unwrap_sql,
    generate_sql,
    readability_rules_for,
)
from src.sql.grounding.glossary import (
    _GLOSSARY_STOPWORDS,
    _SIMPLE_TABLE_COLUMN_RE,
    _build_business_glossary_for_query,
    _build_column_glossary_for_query as _glossary_build_column_glossary_for_query,
    _get_raw_column_glossary,
    _glossary_meaningful_words,
    _load_glossary,
    _load_glossary_lines,
    _load_relationships,
    _term_matches_query,
    clear_knowledge_cache,
)
from src.sql.grounding.values import EntityValueResolver
from src.sql.safety.columns import ColumnRegistry
from src.sql.safety.guard import (
    _DANGEROUS_FUNCTIONS,
    UnsafeQueryError,
    _extract_table_names,
    _is_aggregate_over_zero_rows,
    _is_all_null,
    is_safe_read_query,
)
from src.sql.schema import (
    fetch_sqlite_foreign_keys,
    format_fk_rows,
    format_schema_rows,
)
from src.rag.stages.s10_embeddings import EmbeddingService
from src.rag.stages.s11_vector_store import QdrantStore

logger = logging.getLogger(__name__)

_MAX_RESULT_CACHE_ENTRIES = 256


def _build_column_glossary_for_query(query: str) -> str:
    """Backward-compatible wrapper passing SQLRetriever._column_registry."""
    return _glossary_build_column_glossary_for_query(
        query, registry=SQLRetriever._column_registry
    )


class SQLRetriever:
    """Generates and executes SQL queries for analytical questions."""

    # Backward-compatible class slots synced for DEFAULT_DB_ID.
    _full_schema_cache: str | None = None
    _column_registry: ColumnRegistry | None = None
    # Per-database caches keyed by db_id.
    _full_schema_caches: dict[str, str] = {}
    _column_registries: dict[str, ColumnRegistry] = {}
    _MAX_SCHEMA_CHARS = 30000
    _result_cache: "OrderedDict[tuple[str, str], tuple[float, list[RetrievedChunk]]]" = OrderedDict()

    _DANGEROUS_FUNCTIONS = _DANGEROUS_FUNCTIONS
    _OUTPUT_READABILITY_RULES = _OUTPUT_READABILITY_RULES
    _MAX_DISPLAY_ROWS = 10

    def __init__(
        self,
        router: ProviderRouter,
        vector_store: QdrantStore | None = None,
        embedding_service: EmbeddingService | None = None,
        context: DatabaseContext | None = None,
    ) -> None:
        self._router = router
        self._vector_store = vector_store
        self._embeddings = embedding_service
        self._context = context or build_default_context()
        self._dialect = self._context.profile
        self._glossary = _load_glossary(
            db_id=self._context.db_id,
            knowledge_dir=self._context.knowledge_dir,
        )
        self._relationships = _load_relationships(
            db_id=self._context.db_id,
            knowledge_dir=self._context.knowledge_dir,
        )
        self.last_infra_error: str | None = None
        self.last_query_status: str | None = None

    @classmethod
    def clear_result_cache(cls, db_id: str | None = None) -> None:
        """Clear cached query results, schema cache, column registry, and sampled values.

        When db_id is provided, clears only that database's caches.
        """
        if db_id is None:
            cls._result_cache.clear()
            cls._full_schema_cache = None
            cls._column_registry = None
            cls._full_schema_caches.clear()
            cls._column_registries.clear()
            EntityValueResolver.clear_cache()
            clear_knowledge_cache()
            return

        keys_to_drop = [k for k in cls._result_cache if k[0] == db_id]
        for k in keys_to_drop:
            cls._result_cache.pop(k, None)
        cls._full_schema_caches.pop(db_id, None)
        cls._column_registries.pop(db_id, None)
        if db_id == DEFAULT_DB_ID:
            cls._full_schema_cache = None
            cls._column_registry = None
        EntityValueResolver.clear_cache(db_id)
        clear_knowledge_cache(db_id)

    def _get_cached_schema(self) -> str | None:
        db_id = self._context.db_id
        if db_id in SQLRetriever._full_schema_caches:
            return SQLRetriever._full_schema_caches[db_id]
        if db_id == DEFAULT_DB_ID:
            return SQLRetriever._full_schema_cache
        return None

    def _set_cached_schema(self, schema: str) -> None:
        db_id = self._context.db_id
        SQLRetriever._full_schema_caches[db_id] = schema
        if db_id == DEFAULT_DB_ID:
            SQLRetriever._full_schema_cache = schema

    def _get_column_registry(self) -> ColumnRegistry | None:
        db_id = self._context.db_id
        if db_id in SQLRetriever._column_registries:
            return SQLRetriever._column_registries[db_id]
        if db_id == DEFAULT_DB_ID:
            return SQLRetriever._column_registry
        return None

    def _set_column_registry(self, registry: ColumnRegistry) -> None:
        db_id = self._context.db_id
        SQLRetriever._column_registries[db_id] = registry
        if db_id == DEFAULT_DB_ID:
            SQLRetriever._column_registry = registry

    async def retrieve(self, query: str) -> list[RetrievedChunk]:
        """Convert NL to SQL, execute, and return formatted results (with retry)."""
        self.last_infra_error = None
        self.last_query_status = None
        cache_key = (self._context.db_id, query.strip().lower())
        cached = SQLRetriever._result_cache.get(cache_key)
        if cached is not None:
            cached_at, cached_chunks = cached
            if time.monotonic() - cached_at < settings.sql_result_cache_ttl_seconds:
                logger.info("SQL result cache hit for db=%s query: %s", self._context.db_id, query)
                SQLRetriever._result_cache.move_to_end(cache_key)
                self.last_query_status = "success"
                return [c.model_copy(deep=True) for c in cached_chunks]

        result = await self._retrieve_uncached(query)
        if self.last_infra_error is None:
            while len(SQLRetriever._result_cache) >= _MAX_RESULT_CACHE_ENTRIES:
                SQLRetriever._result_cache.popitem(last=False)
            SQLRetriever._result_cache[cache_key] = (
                time.monotonic(),
                [c.model_copy(deep=True) for c in result],
            )
        return result

    async def _retrieve_uncached(self, query: str) -> list[RetrievedChunk]:
        schema = await self._get_schema(query)
        if not schema:
            self.last_query_status = "not_applicable"
            _log_pipeline_event("sql_schema_empty", {"db_id": self._context.db_id}, query=query)
            return []

        registry = self._get_column_registry()
        last_error = None
        for attempt in range(3):
            sql = await self._generate_sql(query, schema, last_error)
            if not sql:
                self.last_query_status = "not_applicable" if self.last_infra_error is None else "failed"
                return []

            try:
                if registry:
                    validation = registry.validate_columns(sql)
                    if not validation.is_valid:
                        logger.warning("Column validation failed: %s", validation.errors)
                        _log_pipeline_event(
                            "column_hallucination_caught",
                            {
                                "sql": sql,
                                "hallucinated": validation.hallucinated_columns,
                                "errors": validation.errors,
                            },
                            query=query,
                        )
                        last_error = "Column validation failed:\n" + "\n".join(validation.errors)
                        continue

                    if attempt == 0:
                        alias_warnings = registry.validate_aliases(sql, query)
                        if alias_warnings:
                            logger.warning("Alias validation: %s", alias_warnings)
                            _log_pipeline_event(
                                "alias_hallucination_caught",
                                {"sql": sql, "warnings": alias_warnings},
                                query=query,
                            )
                            last_error = "Alias quality issue:\n" + "\n".join(alias_warnings)
                            continue

                if not self._is_safe_read_query(sql):
                    _log_pipeline_event("unsafe_sql_blocked", {"sql": sql}, query=query)
                    raise UnsafeQueryError(f"Unsafe or unparseable SQL generated: {sql}")

                rows = await self._context.run(sql)

                if _is_aggregate_over_zero_rows(sql, rows, self._dialect.sqlglot_dialect):
                    rows = []

                if not rows and attempt == 0:
                    last_error = (
                        "Query executed successfully but returned 0 rows. If that's "
                        "surprising given the question, double-check your JOIN "
                        "conditions reference the correct foreign key columns."
                    )
                    continue

                if not rows:
                    logger.info(
                        "SQL query returned 0 rows after retry — falling back "
                        "to document search."
                    )
                    self.last_query_status = "empty_result"
                    return []

                tables = _extract_table_names(sql, self._dialect.sqlglot_dialect)
                label = f"live_database ({', '.join(tables)})" if tables else "live_database"
                formatted_table = self._format_rows_as_markdown(rows, sql)

                chunk = Chunk(
                    chunk_id="live_sql_001",
                    document_id="live_db",
                    chunk_type=ChunkType.SQL_RESULT,
                    content=formatted_table,
                    document_type=DocumentType.GENERAL,
                    source_file=label,
                )

                _log_pipeline_event(
                    "sql_success",
                    {
                        "sql": sql,
                        "row_count": len(rows),
                        "tables": tables,
                        "attempt": attempt + 1,
                        "db_id": self._context.db_id,
                    },
                    query=query,
                )
                self.last_query_status = "success"
                return [RetrievedChunk(chunk=chunk, score=1.0, retrieval_method="text-to-sql")]

            except UnsafeQueryError as e:
                logger.warning(f"Blocked unsafe SQL query: {e}")
                self.last_query_status = "failed"
                return []
            except Exception as e:
                safe_err = scrub_secrets(str(e))
                logger.error("SQL Execution failed on attempt %d: %s", attempt + 1, safe_err)
                _log_pipeline_event(
                    "execution_error_caught",
                    {"sql": sql, "error": safe_err, "attempt": attempt + 1},
                    query=query,
                )
                if is_non_retryable_db_error(e):
                    self.last_infra_error = safe_err
                    self.last_query_status = "failed"
                    return []
                last_error = safe_err

        logger.warning("SQL generation failed after retry loop. Returning empty results.")
        self.last_query_status = "failed"
        _log_pipeline_event("retry_exhausted", {"last_error": last_error}, query=query)
        return []

    async def _fetch_full_schema(self) -> str:
        """Fetch the full, un-truncated DB schema to initialize the ColumnRegistry."""
        cached_schema = self._get_cached_schema()
        if cached_schema is not None:
            return cached_schema

        try:
            if self._context.schema_fetcher is not None:
                full_schema = await self._context.schema_fetcher()
            else:
                rows = await self._context.run(
                    self._dialect.schema_query,
                    max_rows=20000,
                    timeout_seconds=settings.db_schema_timeout_seconds,
                )
                schema = format_schema_rows(self._dialect, rows)

                if self._dialect.key == "mysql" and self._dialect.fk_query:
                    fk_rows = await self._context.run(
                        self._dialect.fk_query,
                        max_rows=20000,
                        timeout_seconds=settings.db_schema_timeout_seconds,
                    )
                elif self._dialect.key == "sqlite":
                    fk_rows = await fetch_sqlite_foreign_keys(run_query=self._context.run)
                else:
                    fk_rows = []

                fk_text = format_fk_rows(fk_rows)
                full_schema = schema + ("\n\n" + fk_text if fk_text else "")

            self._set_cached_schema(full_schema)
            try:
                self._set_column_registry(
                    ColumnRegistry(full_schema, self._dialect.sqlglot_dialect)
                )
            except Exception as reg_err:
                logger.warning("Failed to build column registry: %s", reg_err)

            return full_schema
        except Exception as e:
            safe_err = scrub_secrets(str(e))
            logger.error("Failed to fetch full schema for db=%s: %s", self._context.db_id, safe_err)
            if self._context.db_id != DEFAULT_DB_ID:
                self.last_infra_error = safe_err
            return ""

    async def _get_schema(self, query: str) -> str:
        """Fetch the full DB schema (cached, capped) for the SQL-generation prompt."""
        full_schema = await self._fetch_full_schema()
        if len(full_schema) <= self._MAX_SCHEMA_CHARS:
            return full_schema

        from src.sql.table_select import select_relevant_tables

        return await select_relevant_tables(
            full_schema,
            query,
            max_chars=self._MAX_SCHEMA_CHARS,
            vector_store=self._vector_store,
            embedding_service=self._embeddings,
            document_id=self._context.qdrant_document_id,
        )

    async def _generate_sql(
        self, query: str, schema: str, last_error: str | None = None
    ) -> str:
        """Prompt the reasoning LLM to generate SQL."""
        rules = readability_rules_for(
            include_erp_rules=self._context.policy.include_erp_rules
        )
        sql, infra_error = await generate_sql(
            router=self._router,
            query=query,
            schema=schema,
            dialect=self._dialect,
            relationships=self._relationships,
            column_registry=self._get_column_registry(),
            last_error=last_error,
            output_readability_rules=rules,
            db_id=self._context.db_id,
            knowledge_dir=self._context.knowledge_dir,
            include_erp_rules=self._context.policy.include_erp_rules,
            run_query=self._context.run,
            allow_value_sampling=self._context.policy.allow_value_sampling,
        )
        if infra_error is not None:
            self.last_infra_error = infra_error
        return sql

    def _is_safe_read_query(self, sql: str) -> bool:
        """Parse the AST and confirm it's a single, side-effect-free read SELECT or UNION."""
        return is_safe_read_query(sql, self._dialect.sqlglot_dialect, profile=self._dialect)

    def _format_rows_as_markdown(self, rows: list[dict[str, Any]], query: str) -> str:
        """Format dictionary rows into a markdown table, capped at 10 rows."""
        if not rows:
            return "No results."

        headers = list(rows[0].keys())
        header_row = "| " + " | ".join(headers) + " |"
        separator_row = "| " + " | ".join(["---"] * len(headers)) + " |"

        table_rows = [f"SQL Query Executed: `{query}`\n", header_row, separator_row]

        shown = 0
        for row in rows:
            if shown >= self._MAX_DISPLAY_ROWS:
                break
            values = [str(row[h]) for h in headers]
            line = "| " + " | ".join(values) + " |"
            table_rows.append(line)
            shown += 1

        result = "\n".join(table_rows)
        total = len(rows)
        if shown < total:
            result += (
                f"\n\n_Showing {shown} of {total} rows (result too large to "
                "display in full). Narrow your question (add a filter, date "
                "range, or LIMIT) to see a different slice._"
            )
        return result


__all__ = [
    "SQLRetriever",
    "UnsafeQueryError",
    "_ABSTAIN_RE",
    "_FENCE_RE",
    "_GLOSSARY_STOPWORDS",
    "_MAX_RESULT_CACHE_ENTRIES",
    "_OUTPUT_READABILITY_RULES",
    "_SIMPLE_TABLE_COLUMN_RE",
    "_SQL_START_RE",
    "_build_business_glossary_for_query",
    "_build_column_glossary_for_query",
    "_extract_table_names",
    "_get_raw_column_glossary",
    "_glossary_meaningful_words",
    "_is_aggregate_over_zero_rows",
    "_is_all_null",
    "_load_glossary",
    "_load_glossary_lines",
    "_load_relationships",
    "_term_matches_query",
    "_unwrap_sql",
    "fetch_sqlite_foreign_keys",
    "format_fk_rows",
    "format_schema_rows",
]
