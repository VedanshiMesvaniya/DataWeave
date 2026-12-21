"""UI API package — connects the React frontend to the RAG backend."""

from __future__ import annotations

from fastapi import APIRouter

from src.api.ui import chats, documents, messages, settings
from src.api.ui.common import (
    _DOCUMENT_PROMPT,
    _PROVIDER_LABELS,
    _PROVIDER_ORDER,
    _TITLE_PROMPT,
    ChatCreate,
    ChatUpdate,
    IngestionCard,
    MessageFeedback,
    SendMessage,
    _clean_title,
    _doc_view,
    _fallback_title,
    _resolve_provider,
)

router = APIRouter()
router.include_router(chats.router)
router.include_router(messages.router)
router.include_router(documents.router)
router.include_router(settings.router)

__all__ = [
    "ChatCreate",
    "ChatUpdate",
    "IngestionCard",
    "MessageFeedback",
    "SendMessage",
    "_DOCUMENT_PROMPT",
    "_PROVIDER_LABELS",
    "_PROVIDER_ORDER",
    "_TITLE_PROMPT",
    "_clean_title",
    "_doc_view",
    "_fallback_title",
    "_resolve_provider",
    "router",
]
