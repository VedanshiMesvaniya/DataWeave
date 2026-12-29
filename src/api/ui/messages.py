"""UI chat messaging, streaming, feedback, titling, and document export endpoints."""

from __future__ import annotations

import datetime
import json
import logging
import re
import uuid
from typing import Any

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import StreamingResponse

from src.api.ui.common import (
    _DOCUMENT_PROMPT,
    _TITLE_PROMPT,
    IngestionCard,
    MessageFeedback,
    SendMessage,
    _clean_title,
    _fallback_title,
    _resolve_db_context,
    _resolve_provider,
)
from src.core.pipeline_metrics import log_event as _log_pipeline_event
from src.core.provider_client import ProviderRouter
from src.core.state import state_manager
from src.models.schemas import ThinkingStep
from src.pipeline.query import QueryPipeline

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/chats/{chat_id}/messages")
async def get_messages(chat_id: str) -> list[dict[str, Any]]:
    """Get all messages for a chat."""
    return state_manager.get_messages(chat_id)


def _chat_db_id(chat_id: str) -> str | None:
    for chat in state_manager.get_chats():
        if chat.get("id") == chat_id:
            return chat.get("db_id")
    return None


@router.post("/chats/{chat_id}/messages")
async def send_message(
    chat_id: str,
    msg: SendMessage,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> dict[str, Any]:
    """Send a message to a chat, process it via RAG, and return the response."""
    db_context = _resolve_db_context(
        msg.db_id,
        x_admin_token,
        chat_db_id=_chat_db_id(chat_id),
    )
    history = state_manager.get_messages(chat_id)

    user_message = {
        "id": f"msg-u-{uuid.uuid4().hex[:8]}",
        "role": "user",
        "content": msg.message,
        "createdAt": datetime.datetime.now(datetime.UTC).isoformat(),
        "chatId": chat_id,
    }
    state_manager.add_message(chat_id, user_message)

    try:
        pipeline = QueryPipeline(
            preferred_provider=_resolve_provider(msg.provider),
            db_context=db_context,
        )
        result = await pipeline.query(msg.message, history=history, chat_id=chat_id)

        assistant_message = {
            "id": f"msg-a-{uuid.uuid4().hex[:8]}",
            "role": "assistant",
            "content": result.answer,
            "createdAt": datetime.datetime.now(datetime.UTC).isoformat(),
            "chatId": chat_id,
            "citations": [c.model_dump() for c in result.citations],
            "modelUsed": result.model_used,
            "usage": result.usage.model_dump(),
        }
        state_manager.add_message(chat_id, assistant_message)
        state_manager.update_chat(chat_id, {"updatedAt": datetime.datetime.now(datetime.UTC).isoformat()})

        return assistant_message

    except Exception:
        logger.exception("Failed to process message")
        error_message = {
            "id": f"msg-e-{uuid.uuid4().hex[:8]}",
            "role": "assistant",
            "content": "Sorry, I wasn't able to process your request. Our AI providers may be temporarily unavailable — please try again in a moment.",
            "createdAt": datetime.datetime.now(datetime.UTC).isoformat(),
            "chatId": chat_id,
        }
        state_manager.add_message(chat_id, error_message)
        return error_message


@router.post("/chats/{chat_id}/messages/stream")
async def send_message_stream(
    chat_id: str,
    msg: SendMessage,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
):
    """Send a message to a chat and stream the RAG response via SSE."""
    db_context = _resolve_db_context(
        msg.db_id,
        x_admin_token,
        chat_db_id=_chat_db_id(chat_id),
    )
    history = state_manager.get_messages(chat_id)

    user_message = {
        "id": f"msg-u-{uuid.uuid4().hex[:8]}",
        "role": "user",
        "content": msg.message,
        "createdAt": datetime.datetime.now(datetime.UTC).isoformat(),
        "chatId": chat_id,
    }
    state_manager.add_message(chat_id, user_message)

    pipeline = QueryPipeline(
        preferred_provider=_resolve_provider(msg.provider),
        db_context=db_context,
    )

    async def event_generator():
        try:
            async for chunk in pipeline.query_stream(msg.message, history=history, chat_id=chat_id):
                if isinstance(chunk, ThinkingStep):
                    yield f"data: {json.dumps({'type': 'thinking', 'step': chunk.model_dump()})}\n\n"
                elif isinstance(chunk, str):
                    yield f"data: {json.dumps({'type': 'chunk', 'text': chunk})}\n\n"
                else:
                    assistant_message = {
                        "id": f"msg-a-{uuid.uuid4().hex[:8]}",
                        "role": "assistant",
                        "content": chunk.answer,
                        "createdAt": datetime.datetime.now(datetime.UTC).isoformat(),
                        "chatId": chat_id,
                        "citations": [c.model_dump() for c in chunk.citations],
                        "modelUsed": chunk.model_used,
                        "thinking": [t.model_dump() for t in chunk.thinking],
                        "usage": chunk.usage.model_dump(),
                    }
                    state_manager.add_message(chat_id, assistant_message)
                    state_manager.update_chat(chat_id, {"updatedAt": datetime.datetime.now(datetime.UTC).isoformat()})

                    yield f"data: {json.dumps({'type': 'done', 'message': assistant_message})}\n\n"
        except Exception:
            logger.exception("Failed to process stream message")
            error_message = {
                "id": f"msg-e-{uuid.uuid4().hex[:8]}",
                "role": "assistant",
                "content": "Sorry, I wasn't able to process your request. Our AI providers may be temporarily unavailable.",
                "createdAt": datetime.datetime.now(datetime.UTC).isoformat(),
                "chatId": chat_id,
            }
            state_manager.add_message(chat_id, error_message)
            yield f"data: {json.dumps({'type': 'error', 'message': error_message})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.post("/chats/{chat_id}/messages/ingestion")
async def persist_ingestion_card(chat_id: str, card: IngestionCard) -> dict[str, Any]:
    """Persist a finished ingestion-progress card so it survives a reload.

    The card streams live during upload (via /upload/stream); once ingestion
    finishes the frontend calls this to keep the step-by-step trace in the chat
    permanently, like a normal message.
    """
    message = {
        "id": card.id,
        "role": "assistant",
        "kind": "ingestion",
        "fileName": card.fileName,
        "status": card.status,
        "steps": card.steps,
        "summary": card.summary,
        "content": card.content,
        "createdAt": card.createdAt,
        "chatId": chat_id,
    }
    state_manager.add_message(chat_id, message)
    state_manager.update_chat(chat_id, {"updatedAt": datetime.datetime.now(datetime.UTC).isoformat()})
    return {"status": "ok"}


@router.post("/chats/{chat_id}/messages/{message_id}/feedback")
async def set_message_feedback(
    chat_id: str, message_id: str, body: MessageFeedback
) -> dict[str, Any]:
    """Persist a thumbs up/down rating and/or comment on an assistant message."""
    if body.feedback not in (None, "up", "down"):
        raise HTTPException(status_code=400, detail="feedback must be 'up', 'down', or null")

    updated = state_manager.set_message_feedback(chat_id, message_id, body.feedback, body.comment)
    if not updated:
        raise HTTPException(status_code=404, detail="Message not found")

    if body.feedback or body.comment:
        messages = state_manager.get_messages(chat_id)
        msg = next((m for m in messages if m.get("id") == message_id), {})

        event_type = f"user_feedback_{body.feedback}" if body.feedback else "user_feedback_comment"
        score_delta = 0
        if body.feedback == "up":
            score_delta = +1
        elif body.feedback == "down":
            score_delta = -1

        _log_pipeline_event(
            event_type,
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "comment": body.comment,
                "answer_preview": (msg.get("content") or "")[:200],
                "model_used": msg.get("modelUsed"),
            },
            score_delta=score_delta,
        )

    return {"status": "ok", "feedback": body.feedback}


@router.post("/chats/{chat_id}/document")
async def generate_chat_document(chat_id: str) -> dict[str, Any]:
    """Restructure a chat into a professional Markdown document (with charts).

    An LLM turns the conversation into a titled, sectioned report and adds
    Mermaid charts where the data supports them — even if the chat itself never
    rendered one. The frontend renders the returned Markdown to a formatted PDF.
    """
    messages = state_manager.get_messages(chat_id)
    turns: list[str] = []
    for m in messages:
        if m.get("kind") == "ingestion" or m.get("status") == "loading":
            continue
        content = (m.get("content") or "").strip()
        if not content:
            continue
        role = "User" if m.get("role") == "user" else "Assistant"
        turns.append(f"{role}: {content}")

    if not turns:
        raise HTTPException(status_code=400, detail="This chat has no content to build a document from.")

    conversation = "\n\n".join(turns)[:12000]

    try:
        provider_router = ProviderRouter()
        markdown = await provider_router.chat(
            "general_qa",
            messages=[{"role": "user", "content": _DOCUMENT_PROMPT.format(conversation=conversation)}],
            temperature=0.4,
            max_tokens=4096,
        )
    except Exception:
        logger.exception("Document generation failed for chat %s", chat_id)
        raise HTTPException(status_code=502, detail="Could not generate the document. Please try again.")

    markdown = (markdown or "").strip()
    markdown = re.sub(r"^```(?:markdown)?\s*|\s*```$", "", markdown).strip()
    if not markdown:
        raise HTTPException(status_code=502, detail="The generated document was empty. Please try again.")

    title_match = re.search(r"^#\s+(.+)$", markdown, flags=re.MULTILINE)
    title = title_match.group(1).strip() if title_match else "Document"

    return {"markdown": markdown, "title": title}


@router.post("/chats/{chat_id}/title")
async def generate_chat_title(chat_id: str) -> dict[str, Any]:
    """Generate a concise, topic-aware title from a chat's first exchange.

    Uses a fast, cheap model (fast_support route) so it never adds meaningful
    latency. Persists the result and returns it. Falls back to a trimmed first
    message if the model is unavailable or returns nothing usable.
    """
    messages = state_manager.get_messages(chat_id)
    first_user = next((m for m in messages if m.get("role") == "user"), None)
    if not first_user or not (first_user.get("content") or "").strip():
        return {"title": None}

    first_assistant = next((m for m in messages if m.get("role") == "assistant"), None)

    conversation = f"User: {first_user['content'][:600]}"
    if first_assistant and (first_assistant.get("content") or "").strip():
        conversation += f"\nAssistant: {first_assistant['content'][:600]}"

    title = ""
    try:
        provider_router = ProviderRouter()
        raw = await provider_router.chat(
            "fast_support",
            messages=[{"role": "user", "content": _TITLE_PROMPT.format(conversation=conversation)}],
            temperature=0.3,
            max_tokens=20,
        )
        title = _clean_title(raw)
    except Exception:
        logger.warning("Title generation LLM call failed — falling back to trimmed prompt")

    if not title or title.lower() == "new chat":
        title = _fallback_title(first_user["content"])

    state_manager.update_chat(chat_id, {"title": title})
    return {"title": title}
