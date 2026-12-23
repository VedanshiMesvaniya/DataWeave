"""Schema Ingestion — sync the live database schema into the vector store."""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from src.core.config import settings
from src.models.schemas import Chunk, ChunkType, DocumentType
from src.sql.context import DatabaseContext, DEFAULT_SCHEMA_DOCUMENT_ID, build_default_context
from src.sql.dialects import SQLDialectProfile
from src.sql.schema import fetch_sqlite_foreign_keys, format_fk_rows, format_schema_rows
from src.rag.stages.s10_embeddings import EmbeddingService
from src.rag.stages.s11_vector_store import QdrantStore

logger = logging.getLogger(__name__)

SCHEMA_DOCUMENT_ID = DEFAULT_SCHEMA_DOCUMENT_ID


def _split_mysql_tables(rows: list[dict[str, Any]]) -> dict[str, str]:
    """Group MySQL information_schema rows into per-table CREATE-TABLE-like text."""
    tables: dict[str, list[str]] = {}
    for row in rows:
        comment = row.get("column_comment") or ""
        suffix = f"  -- {comment}" if comment else ""
        tables.setdefault(row["table_name"], []).append(
            f"  {row['column_name']} {row['data_type']}{suffix}"
        )
    return {
        name: f"TABLE {name} (\n" + ",\n".join(cols) + "\n)"
        for name, cols in tables.items()
    }


def _split_sqlite_tables(rows: list[dict[str, Any]]) -> dict[str, str]:
    """Split SQLite sqlite_master rows into per-table CREATE statements."""
    return {
        row["name"]: row["sql"]
        for row in rows
        if row.get("name") != "sqlite_sequence" and row.get("sql")
    }


def _split_schema_by_table(
    dialect: SQLDialectProfile, rows: list[dict[str, Any]]
) -> dict[str, str]:
    """Return {table_name: schema_text} for each table in the database."""
    if dialect.key == "mysql":
        return _split_mysql_tables(rows)
    if dialect.key == "sqlite":
        return _split_sqlite_tables(rows)
    raise ValueError(f"Unsupported dialect key {dialect.key!r}")


async def sync_live_schema(
    embedding_service: EmbeddingService | None = None,
    vector_store: QdrantStore | None = None,
    context: DatabaseContext | None = None,
) -> dict[str, Any]:
    """Fetch the live DB schema, chunk per table, embed, and upsert to Qdrant."""
    from src.core.rate_limiter import get_shared_rate_limiter

    ctx = context or build_default_context()
    rate_limiter = get_shared_rate_limiter()
    embeddings = embedding_service or EmbeddingService(rate_limiter)
    store = vector_store or QdrantStore(embedding_service=embeddings)

    dialect = ctx.profile
    doc_id = ctx.qdrant_document_id

    fk_map: dict[str, list[str]] = {}
    if ctx.table_splitter is not None:
        table_schemas = await ctx.table_splitter()
        if not table_schemas:
            return {"status": "error", "message": "No tables found in schema"}
    else:
        schema_rows = await ctx.run(dialect.schema_query, max_rows=20000)
        if not schema_rows:
            return {"status": "error", "message": "No schema rows returned from database"}

        table_schemas = _split_schema_by_table(dialect, schema_rows)

        try:
            if dialect.key == "mysql" and dialect.fk_query:
                fk_rows = await ctx.run(dialect.fk_query, max_rows=20000)
            elif dialect.key == "sqlite":
                fk_rows = await fetch_sqlite_foreign_keys(run_query=ctx.run)
            else:
                fk_rows = []

            for fk_row in fk_rows:
                from_table = fk_row.get("table_name") or fk_row.get("TABLE_NAME", "")
                from_col = fk_row.get("column_name") or fk_row.get("COLUMN_NAME", "")
                to_table = fk_row.get("referenced_table_name") or fk_row.get("REFERENCED_TABLE_NAME", "")
                to_col = fk_row.get("referenced_column_name") or fk_row.get("REFERENCED_COLUMN_NAME", "")
                if from_table and to_table:
                    fk_line = f"  FOREIGN KEY ({from_col}) REFERENCES {to_table}({to_col})"
                    fk_map.setdefault(from_table, []).append(fk_line)
        except Exception as e:
            logger.warning("Could not fetch FK info for schema sync: %s", e)

    chunks: list[Chunk] = []
    source_prefix = "live_database" if ctx.db_id == "default" else f"live_database/{ctx.db_id}"
    id_prefix = "schema" if ctx.db_id == "default" else f"schema_{ctx.db_id}"
    for table_name, schema_text in table_schemas.items():
        if table_name in fk_map:
            schema_text += "\n" + "\n".join(fk_map[table_name])

        chunk_id = f"{id_prefix}_{table_name}_{hashlib.md5(schema_text.encode()).hexdigest()[:8]}"
        chunks.append(
            Chunk(
                chunk_id=chunk_id,
                document_id=doc_id,
                chunk_type=ChunkType.SQL_SCHEMA,
                content=schema_text,
                token_count=len(schema_text) // 4,
                document_type=DocumentType.DATABASE,
                source_file=f"{source_prefix}/{table_name}",
            )
        )

    if not chunks:
        return {"status": "error", "message": "No tables found in schema"}

    try:
        await store.delete_document(doc_id)
        logger.info("Deleted old schema chunks from Qdrant for document_id=%s", doc_id)
    except Exception as e:
        logger.warning("Could not delete old schema chunks (may not exist yet): %s", e)

    vectors, sparse_vectors = await embeddings.embed_chunks(chunks)
    await store.upsert(chunks, vectors, sparse_vectors)

    logger.info(
        "Schema sync complete for db_id=%s: %d tables embedded and upserted to Qdrant",
        ctx.db_id,
        len(chunks),
    )

    return {
        "status": "ok",
        "db_id": ctx.db_id,
        "tables_synced": len(chunks),
        "table_names": sorted(table_schemas.keys()),
    }
