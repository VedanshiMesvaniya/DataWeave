"""Query API — RAG query endpoint."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from src.api.security import require_admin_token
from src.pipeline.query import QueryPipeline
from src.sql.context import DEFAULT_DB_ID
from src.sql.registry import DatabaseNotFoundError, RegistryError, build_saved_context
from src.sql.secrets import SecretKeyError

logger = logging.getLogger(__name__)
router = APIRouter()


class QueryRequest(BaseModel):
    """Request body for the query endpoint."""

    question: str
    top_k: int = 30
    rerank_top_k: int = 6
    filters: dict[str, Any] | None = None
    db_id: str | None = None
    """Optional saved database ID. Omit (or pass ``"default"``) for the .env DB."""
    """Optional metadata filters to constrain retrieval.

    Supported keys:
    - ``document_type`` (str): exact match on document type enum value.
    - ``source_file`` (str): substring match on the source filename.
    - ``page_number`` (int): retrieve only chunks at or after this page.
    - ``document_id`` (str): restrict to a specific ingested document.
    - ``chunk_type`` (str): exact match on chunk type (prose, table, etc.).

    Example::

        {"source_file": "q3_report.pdf", "page_number": 10}
    """


@router.post("/query")
async def query_documents(
    request: QueryRequest,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> dict:
    """Query ingested documents using the RAG pipeline.

    Supports optional metadata filtering via the ``filters`` field to
    constrain retrieval to specific document types, files, or page ranges.
    """
    if not request.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty")

    db_context = None
    requested_db_id = (request.db_id or "").strip()
    if requested_db_id and requested_db_id != DEFAULT_DB_ID:
        require_admin_token(x_admin_token)
        try:
            db_context = build_saved_context(requested_db_id)
        except DatabaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SecretKeyError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except RegistryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        pipeline = QueryPipeline(db_context=db_context)
        result = await pipeline.query(request.question, filters=request.filters)
        return {
            "status": "success",
            "query": result.query,
            "answer": result.answer,
            "citations": [c.model_dump() for c in result.citations],
            "model_used": result.model_used,
            "chunks_retrieved": result.chunks_retrieved,
            "chunks_after_rerank": result.chunks_after_rerank,
            "filters_applied": request.filters,
        }
    except Exception:
        # Log the full error server-side; return a generic message so internal
        # details (paths, provider errors, keys in messages) don't leak.
        logger.exception("Query failed")
        raise HTTPException(status_code=500, detail="Query failed. Please try again.")
