"""Shared schemas, prompts, and helpers for the UI API package."""

from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel

from src.api.security import require_admin_token
from src.core.config import settings
from src.core.state import state_manager
from src.sql.context import DEFAULT_DB_ID, DatabaseContext
from src.sql.registry import DatabaseNotFoundError, RegistryError, build_saved_context
from src.sql.secrets import SecretKeyError

# Human-readable labels + display order for the provider picker. OpenRouter
# leads because it's the default soft pin.
_PROVIDER_LABELS = {
    "openrouter": "OpenRouter",
    "gemini": "Gemini",
    "groq": "Groq",
    "nvidia_nim": "NVIDIA NIM",
}
_PROVIDER_ORDER = ["openrouter", "gemini", "groq", "nvidia_nim"]


_DOCUMENT_PROMPT = """You are a professional report writer. Convert the following conversation between a user and an AI assistant into a polished, standalone professional document in Markdown.

Requirements:
- Begin with a single H1 title (`# Title`) and a one-paragraph executive summary.
- Organize the content into logical sections with `##` headings; use `###` for sub-points.
- Write in clear, professional prose. Do NOT reproduce the chat turns verbatim and do NOT refer to "the user" or "the assistant".
- Preserve every fact, figure, and inline citation marker (like [1], [2]) exactly as they appear.
- Where the conversation contains quantitative data (comparisons, rankings, distributions, trends, totals), ADD a fitting chart as a fenced ```mermaid code block:
  - Bar/line data → `xychart-beta`
  - Proportions/shares → `pie`
  Only add a chart when the underlying numbers are actually present in the conversation. Never invent data. If nothing is chartable, add no charts.
- If the conversation already includes charts, keep and refine them.
- If a References/Sources list is present, keep it at the end.

Output ONLY the Markdown document — no preamble, no code fences around the whole thing.

Conversation:
---
{conversation}
---"""


_TITLE_PROMPT = """You write short, clear titles for chat conversations.

Given the first exchange below, reply with a concise title of 3 to 6 words that
captures the main topic. Use Title Case. Do NOT use quotes, a trailing period,
or the word "chat". If there is no real topic (e.g. only a greeting), reply with
exactly: New Chat

Conversation:
{conversation}

Title:"""


def _clean_title(raw: str) -> str:
    """Normalize an LLM title response into a clean, bounded title string."""
    text = (raw or "").strip()
    if not text:
        return ""
    text = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    text = re.sub(r"^(chat\s+)?title\s*[:\-]\s*", "", text, flags=re.IGNORECASE)
    text = text.strip().strip("\"'“”‘’").strip()
    text = text.rstrip(".!?,;:").strip()
    if len(text) > 60:
        text = text[:57].rstrip() + "..."
    return text


def _fallback_title(prompt: str) -> str:
    """Deterministic fallback when LLM titling is unavailable: trim the prompt."""
    trimmed = (prompt or "").strip()
    if len(trimmed) <= 48:
        return trimmed or "New Chat"
    return trimmed[:45].rstrip() + "..."


def _resolve_provider(requested: str | None) -> str | None:
    """Resolve the effective soft-pin provider for a request."""
    candidate = requested
    if candidate is None:
        candidate = state_manager.get_settings().get("provider")
    if candidate is None:
        candidate = settings.default_provider

    normalized = (candidate or "").strip().lower()
    return normalized if normalized and normalized != "auto" else None


def _doc_view(entry: dict[str, Any], version_count: int = 1) -> dict[str, Any]:
    """Shape a registry entry into the document view the frontend expects."""
    return {
        "id": entry.get("document_id", ""),
        "name": entry.get("filename", "Unknown"),
        "sizeBytes": entry.get("file_size_bytes", 0),
        "chunks": entry.get("total_chunks", 0),
        "ingestedAt": entry.get("created_at", ""),
        "lineageRoot": entry.get("lineage_root", entry.get("document_id", "")),
        "supersedes": entry.get("supersedes"),
        "versionCount": version_count,
    }


def _resolve_db_context(
    requested_db_id: str | None,
    x_admin_token: str | None,
    *,
    chat_db_id: str | None = None,
) -> DatabaseContext | None:
    """Resolve db_id for chat/message endpoints.

    Missing or 'default' returns None (uses the .env default context).
    Any non-default db_id requires X-Admin-Token and raises 404 if unknown.
    """
    raw = requested_db_id if requested_db_id is not None else chat_db_id
    db_id = (raw or "").strip()
    if not db_id or db_id == DEFAULT_DB_ID:
        return None
    require_admin_token(x_admin_token)
    try:
        return build_saved_context(db_id)
    except DatabaseNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SecretKeyError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class ChatCreate(BaseModel):
    title: str = "New Chat"
    db_id: str | None = None


class ChatUpdate(BaseModel):
    title: str


class SendMessage(BaseModel):
    message: str
    provider: str | None = None
    db_id: str | None = None


class MessageFeedback(BaseModel):
    feedback: str | None = None
    comment: str | None = None


class IngestionCard(BaseModel):
    """A persisted ingestion-progress card (the step-by-step upload trace)."""
    id: str
    fileName: str
    status: str
    steps: list[dict[str, Any]]
    summary: dict[str, Any] | None = None
    content: str = ""
    createdAt: str
