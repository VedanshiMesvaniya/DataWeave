"""Saved database connection management endpoints (/api/databases)."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from src.api.security import require_admin_token
from src.core.query_cache import get_shared_retrieval_cache
from src.sql.context import DEFAULT_DB_ID, schema_document_id_for
from src.sql.dialects import get_dialect_profile, get_enabled_profiles
from src.sql.engine_factory import dispose_engine, probe_engine_connection
from src.sql.registry import (
    DatabaseNotFoundError,
    RegistryError,
    build_saved_context,
    default_public_summary,
    delete_connection,
    list_connections,
    prepare_runtime_params,
    save_connection,
    validate_db_id,
)
from src.sql.retriever import SQLRetriever
from src.sql.schema_sync import sync_live_schema
from src.sql.secrets import SecretKeyError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/databases", dependencies=[Depends(require_admin_token)])


class DatabaseTestRequest(BaseModel):
    engine: str
    params: dict[str, Any] = Field(default_factory=dict)


class DatabaseCreateRequest(BaseModel):
    db_id: str
    engine: str
    name: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    allow_value_sampling: bool = False


@router.get("/engines")
async def list_engines() -> dict[str, Any]:
    """Return enabled SQL engines and their non-secret connection form metadata."""
    return {"engines": [p.to_engine_dict() for p in get_enabled_profiles()]}


@router.post("/test")
async def test_database(req: DatabaseTestRequest) -> dict[str, Any]:
    """Connect, run a minimal ping query, close, and report {ok, error}."""
    try:
        profile = get_dialect_profile(req.engine)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not profile.enabled:
        raise HTTPException(
            status_code=400,
            detail=f"Engine {profile.key!r} is disabled until live-server tests pass.",
        )

    try:
        password = str(req.params.get("password") or "") or None
        runtime_params = prepare_runtime_params(profile, req.params, password=password)
    except RegistryError as exc:
        return {"ok": False, "error": str(exc)}

    ok, error = await probe_engine_connection(profile, runtime_params)
    return {"ok": ok, "error": error}


@router.post("")
async def create_database(req: DatabaseCreateRequest) -> dict[str, Any]:
    """Test connectivity, encrypt password, and save a new database connection."""
    try:
        validate_db_id(req.db_id)
        profile = get_dialect_profile(req.engine)
    except (RegistryError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not profile.enabled:
        raise HTTPException(
            status_code=400,
            detail=f"Engine {profile.key!r} is disabled until live-server tests pass.",
        )

    try:
        password = str(req.params.get("password") or "") or None
        runtime_params = prepare_runtime_params(profile, req.params, password=password)
    except RegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    ok, error = await probe_engine_connection(profile, runtime_params)
    if not ok:
        raise HTTPException(
            status_code=400,
            detail=f"Connection test failed: {error or 'unknown error'}",
        )

    try:
        saved = save_connection(
            db_id=req.db_id,
            engine=profile.key,
            name=req.name,
            params=req.params,
            allow_value_sampling=req.allow_value_sampling,
        )
    except SecretKeyError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (RegistryError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return saved.to_public_dict()


@router.get("")
async def get_databases() -> dict[str, Any]:
    """List the default (.env) database and all saved connections (no secrets)."""
    items = [default_public_summary()]
    items.extend(c.to_public_dict() for c in list_connections())
    return {"databases": items}


@router.delete("/{db_id}")
async def remove_database(db_id: str) -> dict[str, Any]:
    """Delete a saved DB entry, pool, local knowledge folder, caches, and Qdrant vectors."""
    if db_id == DEFAULT_DB_ID:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete the '{DEFAULT_DB_ID}' database.",
        )

    await dispose_engine(db_id)
    try:
        delete_connection(db_id)
    except DatabaseNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    SQLRetriever.clear_result_cache(db_id)
    get_shared_retrieval_cache().invalidate_db(db_id)

    from src.core.config import settings

    if settings.qdrant_url and settings.qdrant_api_key:
        try:
            from src.rag.stages.s11_vector_store import QdrantStore

            store = QdrantStore()
            await store.delete_document(schema_document_id_for(db_id))
        except Exception as exc:
            logger.warning("Could not delete Qdrant schema vectors for %s: %s", db_id, exc)

    return {"status": "deleted", "db_id": db_id}


@router.post("/{db_id}/sync-schema")
async def sync_database_schema(db_id: str) -> dict[str, Any]:
    """Reload schema vectors into Qdrant and clear all caches for db_id."""
    if db_id == DEFAULT_DB_ID:
        context = None
    else:
        try:
            context = build_saved_context(db_id)
        except DatabaseNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SecretKeyError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except RegistryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    result = await sync_live_schema(context=context)
    SQLRetriever.clear_result_cache(db_id)
    get_shared_retrieval_cache().invalidate_db(db_id)

    if result.get("status") != "ok":
        raise HTTPException(
            status_code=502,
            detail=result.get("message", "Schema sync failed."),
        )
    return result
