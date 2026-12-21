"""UI provider status, pipeline metrics, settings, and schema sync endpoints."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from src.api.ui.common import _PROVIDER_LABELS, _PROVIDER_ORDER
from src.core.config import settings as app_settings
from src.core.pipeline_metrics import get_score_summary
from src.core.provider_client import ProviderRouter
from src.core.state import state_manager

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/providers")
async def get_providers() -> dict[str, Any]:
    """List selectable model providers for the settings picker.

    Only providers with a configured API key are offered, plus an always-present
    "Auto" option. OpenRouter leads the list and is the default soft pin; if it
    isn't configured, the effective default degrades to "auto".
    """
    provider_router = ProviderRouter()
    available = {
        name for name, provider in provider_router._providers.items() if provider.is_available
    }
    ordered = [n for n in _PROVIDER_ORDER if n in available] + [
        n for n in sorted(available) if n not in _PROVIDER_ORDER
    ]

    options = [{"id": "auto", "label": "Auto (recommended)"}]
    options += [{"id": n, "label": _PROVIDER_LABELS.get(n, n)} for n in ordered]

    default = (app_settings.default_provider or "auto").strip().lower()
    if default != "auto" and default not in available:
        default = "auto"

    return {"providers": options, "default": default}


@router.get("/providers/usage")
async def get_provider_usage() -> dict[str, Any]:
    """Live per-provider quota usage for the settings usage meter.

    Reads the process-wide RateLimiter (shared across all requests), so the
    RPM/RPD figures reflect real, cumulative traffic rather than a single
    request. Only providers with a configured API key are reported; each entry
    carries used/limit for both the per-minute and per-day windows plus any
    remaining 429 backoff.
    """
    from src.core.rate_limiter import get_shared_rate_limiter

    provider_router = ProviderRouter()
    available = [
        name for name, provider in provider_router._providers.items() if provider.is_available
    ]
    snapshot = get_shared_rate_limiter().usage_snapshot(available)

    ordered = [n for n in _PROVIDER_ORDER if n in available] + [
        n for n in sorted(available) if n not in _PROVIDER_ORDER
    ]
    providers = []
    for name in ordered:
        s = snapshot.get(name, {})
        providers.append(
            {
                "id": name,
                "label": _PROVIDER_LABELS.get(name, name),
                "rpmUsed": s.get("rpm_used", 0),
                "rpmLimit": s.get("rpm_limit", 0),
                "rpdUsed": s.get("rpd_used", 0),
                "rpdLimit": s.get("rpd_limit", 0),
                "backoffSeconds": s.get("backoff_seconds", 0),
            }
        )
    return {"providers": providers}


@router.get("/pipeline/metrics")
async def get_pipeline_metrics() -> dict[str, Any]:
    """Aggregated pipeline performance: total score, catches, blunders, breakdown."""
    return get_score_summary()


@router.get("/settings")
async def get_settings() -> dict[str, Any]:
    """Get UI settings."""
    return state_manager.get_settings()


@router.post("/settings")
async def save_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Save UI settings."""
    return state_manager.save_settings(settings)


@router.post("/settings/sync-schema")
async def sync_schema() -> dict[str, Any]:
    """Sync the live database schema into the vector store for Schema RAG.

    Fetches all tables from the configured database, embeds each table's
    CREATE TABLE statement as a separate chunk, and upserts them into
    Qdrant.  Old schema chunks are deleted first to avoid stale data.
    """
    from src.sql.schema_sync import sync_live_schema

    try:
        result = await sync_live_schema()
        return result
    except Exception as e:
        logger.error("Schema sync failed: %s", e)
        raise HTTPException(status_code=500, detail=f"Schema sync failed: {e}")
