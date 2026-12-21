"""UI chat management and overview endpoints."""

from __future__ import annotations

import datetime
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException

from src.api.ui.common import ChatCreate, ChatUpdate
from src.core.provider_client import ProviderRouter
from src.core.state import state_manager

router = APIRouter()


@router.get("/overview")
async def get_overview() -> dict[str, Any]:
    """Overview stats for the UI dashboard."""
    provider_router = ProviderRouter()
    has_llm = any(p.is_available for p in provider_router._providers.values())

    return {
        "backendStatus": "online",
        "ollamaStatus": "inactive",
        "vectorStatus": "ready",
        "modelLabel": "Auto-routed via ProviderRouter" if has_llm else "No Providers Configured",
        "contextTokens": 8192,
        "privacyLabel": "Zero-Cost Free Tier API",
    }


@router.get("/chats")
async def get_chats() -> list[dict[str, Any]]:
    """List all chats."""
    return state_manager.get_chats()


@router.post("/chats")
async def create_chat(chat_data: ChatCreate) -> dict[str, Any]:
    """Create a new chat."""
    chat = {
        "id": f"chat-{uuid.uuid4().hex[:8]}",
        "title": chat_data.title,
        "updatedAt": datetime.datetime.now(datetime.UTC).isoformat(),
    }
    state_manager.create_chat(chat)
    return chat


@router.patch("/chats/{chat_id}")
async def update_chat(chat_id: str, chat_data: ChatUpdate) -> dict[str, Any]:
    """Rename a chat."""
    updated = state_manager.update_chat(chat_id, {"title": chat_data.title})
    if not updated:
        raise HTTPException(status_code=404, detail="Chat not found")
    return updated


@router.delete("/chats/{chat_id}")
async def delete_chat(chat_id: str) -> dict[str, str]:
    """Delete a chat."""
    state_manager.delete_chat(chat_id)
    from src.core.query_cache import get_shared_retrieval_cache
    get_shared_retrieval_cache().invalidate_chat(chat_id)
    return {"status": "success"}
