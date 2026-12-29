"""Admin-token authentication dependency for sensitive database endpoints."""

from __future__ import annotations

import hmac

from fastapi import Header, HTTPException

from src.core.config import settings


def require_admin_token(
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> None:
    """Enforce X-Admin-Token matching DB_ADMIN_TOKEN. Fails closed when unset."""
    expected = (settings.db_admin_token or "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Database management is disabled: DB_ADMIN_TOKEN is not configured.",
        )
    if not x_admin_token or not hmac.compare_digest(x_admin_token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=403,
            detail="Invalid or missing X-Admin-Token header.",
        )
