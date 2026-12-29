"""Whole-table schema selection for large databases (> max_chars).

Uses Qdrant per-table schema vectors (when available) to rank tables against
the user's question, expands the selection with directly FK-linked tables, and
packs complete tables only — never cutting in the middle of a table definition.
Logs every omitted table name.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from src.models.schemas import ChunkType

logger = logging.getLogger(__name__)

_TABLE_HEADER_RE = re.compile(
    r"^(?:TABLE\s+[`\"'\[]?(\w+)[`\"'\]]?|CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"'\[]?(\w+)[`\"'\]]?)",
    re.IGNORECASE,
)
_FK_LINE_RE = re.compile(
    r"^\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*->\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*$"
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "what", "which",
    "show", "list", "all", "give", "get", "how", "many", "much", "top",
    "most", "best", "are", "was", "were", "have", "has", "had", "per",
})


def parse_schema_blocks(full_schema: str) -> tuple[dict[str, str], dict[str, set[str]], str]:
    """Split formatted schema text into {table: block}, bidirectional FK graph, and raw FK section."""
    fk_marker = "\n\nForeign Keys:\n"
    fk_section = ""
    body = full_schema
    if fk_marker in full_schema:
        body, fk_body = full_schema.split(fk_marker, 1)
        fk_section = "Foreign Keys:\n" + fk_body

    blocks: dict[str, str] = {}
    if re.search(r"(?im)^CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\b", body):
        raw_parts = re.split(r"(?im)(?=^CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\b)", body)
    else:
        raw_parts = re.split(r"(?m)(?=^TABLE\s+)", body)

    for part in raw_parts:
        chunk = part.strip()
        if not chunk:
            continue
        m = _TABLE_HEADER_RE.match(chunk)
        if not m:
            continue
        table_name = m.group(1) or m.group(2)
        if table_name:
            blocks[table_name] = chunk

    fk_graph: dict[str, set[str]] = {}
    if fk_section:
        for line in fk_section.splitlines()[1:]:
            fm = _FK_LINE_RE.match(line)
            if not fm:
                continue
            src, _, dst, _ = fm.groups()
            fk_graph.setdefault(src, set()).add(dst)
            fk_graph.setdefault(dst, set()).add(src)

    return blocks, fk_graph, fk_section


def _keyword_score(query: str, table_name: str, block_text: str) -> float:
    tokens = {
        tok for tok in _TOKEN_RE.findall(query.lower())
        if len(tok) >= 3 and tok not in _STOPWORDS
    }
    if not tokens:
        return 0.0
    name_lower = table_name.lower()
    text_lower = block_text.lower()
    score = 0.0
    for tok in tokens:
        if tok in name_lower:
            score += 3.0
        elif tok in text_lower:
            score += 1.0
    return score


async def _rank_tables_with_qdrant(
    query: str,
    table_names: list[str],
    *,
    vector_store: Any,
    embedding_service: Any,
    document_id: str,
) -> list[str] | None:
    if vector_store is None or embedding_service is None:
        return None
    try:
        dense, sparse = await embedding_service.embed_query(query)
        results = await vector_store.search_hybrid(
            query_vector=dense,
            sparse_vector=sparse,
            top_k=min(max(20, len(table_names)), 100),
            filters={
                "document_id": document_id,
                "chunk_type": ChunkType.SQL_SCHEMA.value,
            },
        )
        known_lower = {t.lower(): t for t in table_names}
        ranked: list[str] = []
        for item in results:
            src = (item.chunk.source_file or "").rsplit("/", 1)[-1].lower()
            real = known_lower.get(src)
            if real and real not in ranked:
                ranked.append(real)
        return ranked or None
    except Exception as exc:
        logger.debug("Qdrant table ranking unavailable, falling back to keywords: %s", exc)
        return None


async def select_relevant_tables(
    full_schema: str,
    query: str,
    *,
    max_chars: int = 30000,
    vector_store: Any = None,
    embedding_service: Any = None,
    document_id: str = "live_db_schema",
) -> str:
    """Return whole-table schema text within max_chars, expanding direct FKs."""
    if len(full_schema) <= max_chars:
        return full_schema

    blocks, fk_graph, fk_section = parse_schema_blocks(full_schema)
    if not blocks:
        logger.warning(
            "Schema text (%d chars) exceeds cap %d and could not split by table — truncating.",
            len(full_schema),
            max_chars,
        )
        return full_schema[:max_chars] + "\n-- (schema truncated)"

    table_names = list(blocks.keys())
    ranked = await _rank_tables_with_qdrant(
        query,
        table_names,
        vector_store=vector_store,
        embedding_service=embedding_service,
        document_id=document_id,
    )
    if ranked:
        seen = set(ranked)
        ordered = ranked + [t for t in table_names if t not in seen]
    else:
        ordered = sorted(
            table_names,
            key=lambda t: (-_keyword_score(query, t, blocks[t]), t.lower()),
        )

    # Build priority order: top seed tables followed immediately by their direct FK neighbors.
    expanded: list[str] = []
    seen_expanded: set[str] = set()
    seed_count = min(8, len(ordered))
    for seed in ordered[:seed_count]:
        if seed not in seen_expanded:
            expanded.append(seed)
            seen_expanded.add(seed)
        for neighbor in sorted(fk_graph.get(seed, ())):
            if neighbor in blocks and neighbor not in seen_expanded:
                expanded.append(neighbor)
                seen_expanded.add(neighbor)
    for remaining in ordered:
        if remaining not in seen_expanded:
            expanded.append(remaining)
            seen_expanded.add(remaining)

    fk_reserve = min(len(fk_section) + 2, max_chars // 4) if fk_section else 0
    budget = max(0, max_chars - fk_reserve)

    selected: list[str] = []
    omitted: list[str] = []
    used = 0
    for name in expanded:
        block = blocks[name]
        addition = len(block) + (2 if selected else 0)
        if used + addition <= budget:
            selected.append(name)
            used += addition
        else:
            omitted.append(name)

    if omitted:
        logger.warning(
            "Schema (%d chars > %d): selected %d table(s), omitted %d table(s): %s",
            len(full_schema),
            max_chars,
            len(selected),
            len(omitted),
            ", ".join(sorted(omitted)),
        )

    selected_text = "\n\n".join(blocks[n] for n in selected)
    selected_set = set(selected)
    if fk_section:
        kept_fk_lines = []
        for line in fk_section.splitlines()[1:]:
            fm = _FK_LINE_RE.match(line)
            if fm and fm.group(1) in selected_set and fm.group(3) in selected_set:
                kept_fk_lines.append(line)
        if kept_fk_lines:
            selected_text += "\n\nForeign Keys:\n" + "\n".join(kept_fk_lines)

    return selected_text
