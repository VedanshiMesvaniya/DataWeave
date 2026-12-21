"""UI document listing, version history, and deletion endpoints."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from src.api.ui.common import _doc_view

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/documents")
async def get_documents() -> list[dict[str, Any]]:
    """List the ingested documents (active versions only).

    Reads from the ingestion registry (ingested_files.json) — the single source
    of truth the ingestion pipeline populates. Only the current (active) version
    of each lineage is listed; superseded versions are hidden here but remain
    queryable via ``/documents/{id}/versions``.
    """
    from src.rag.ingestion_registry import IngestionRegistry

    registry = IngestionRegistry()
    all_entries = registry.get_all().values()

    version_counts: dict[str, int] = {}
    for e in all_entries:
        root = e.get("lineage_root", e.get("document_id", ""))
        version_counts[root] = version_counts.get(root, 0) + 1

    documents = [
        _doc_view(e, version_counts.get(e.get("lineage_root", e.get("document_id", "")), 1))
        for e in all_entries
        if e.get("active", True)
    ]
    documents.sort(key=lambda d: d.get("ingestedAt", ""), reverse=True)
    return documents


@router.get("/documents/{document_id}/versions")
async def get_document_versions(document_id: str) -> list[dict[str, Any]]:
    """Return the full version history of a document's lineage, oldest first."""
    from src.rag.ingestion_registry import IngestionRegistry

    registry = IngestionRegistry()
    entry = registry.get_by_document_id(document_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Document not found")

    root = entry.get("lineage_root", document_id)
    versions = registry.get_versions(root)
    return [
        {**_doc_view(v, len(versions)), "active": v.get("active", True)}
        for v in versions
    ]


@router.get("/documents/{document_id}/chunks")
async def get_document_chunks(document_id: str) -> dict[str, Any]:
    """Return document metadata, version history, and stored chunks."""
    from src.rag.ingestion_registry import IngestionRegistry
    from src.rag.stages.s11_vector_store import QdrantStore

    registry = IngestionRegistry()
    entry = registry.get_by_document_id(document_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Document not found")

    root = entry.get("lineage_root", document_id)
    versions = registry.get_versions(root)
    chunks = await QdrantStore().get_document_chunks(document_id)

    return {
        "document": _doc_view(entry, len(versions)),
        "versions": [
            {**_doc_view(v, len(versions)), "active": v.get("active", True)}
            for v in versions
        ],
        "chunks": chunks,
    }


@router.delete("/documents/{document_id}")
async def delete_document(document_id: str) -> dict[str, Any]:
    """Delete a document version from both the vector store and the registry."""
    from src.core.query_cache import get_shared_retrieval_cache
    from src.rag.ingestion_registry import IngestionRegistry
    from src.rag.stages.s11_vector_store import QdrantStore

    registry = IngestionRegistry()
    if registry.get_by_document_id(document_id) is None:
        raise HTTPException(status_code=404, detail="Document not found")

    try:
        await QdrantStore().delete_document(document_id)
    except Exception:
        logger.exception("Failed to delete vectors for document %s", document_id)
        raise HTTPException(status_code=500, detail="Failed to delete document vectors")

    registry.unregister(document_id)
    get_shared_retrieval_cache().invalidate_all()
    return {"status": "deleted", "document_id": document_id}
