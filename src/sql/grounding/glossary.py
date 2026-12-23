"""Business glossary, column glossary, and table relationship loaders (per-DB)."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from src.core.config import CONFIG_DIR
from src.core.pipeline_metrics import log_event as _log_pipeline_event
from src.sql.safety.columns import ColumnRegistry

logger = logging.getLogger(__name__)

_DEFAULT_DB_ID = "default"
_UNSET: Any = object()

_SIMPLE_TABLE_COLUMN_RE = re.compile(r"^([A-Za-z_]\w*)\.([A-Za-z_]\w*)$")

_GLOSSARY_STOPWORDS = frozenset({
    "the", "a", "an", "of", "to", "in", "on", "for", "and", "or", "is", "are",
    "was", "were", "be", "by", "as", "at", "no", "not", "with", "from", "id",
})

_relationships_cache: dict[tuple[str, str], str] = {}
_glossary_lines_cache: dict[tuple[str, str], tuple[str, ...]] = {}
_column_glossary_cache: dict[tuple[str, str], dict] = {}


def _resolve_knowledge_dir(db_id: str, knowledge_dir: Any) -> Path | None:
    if knowledge_dir is _UNSET:
        return CONFIG_DIR if db_id == _DEFAULT_DB_ID else None
    if knowledge_dir is None:
        return None
    return Path(knowledge_dir)


def _cache_key(db_id: str, kdir: Path | None) -> tuple[str, str]:
    return (db_id or _DEFAULT_DB_ID, str(kdir) if kdir is not None else "")


def clear_knowledge_cache(db_id: str | None = None) -> None:
    """Drop cached glossary/relationship entries for one DB, or all when None."""
    if db_id is None:
        _relationships_cache.clear()
        _glossary_lines_cache.clear()
        _column_glossary_cache.clear()
        return
    target = db_id or _DEFAULT_DB_ID
    for store in (_relationships_cache, _glossary_lines_cache, _column_glossary_cache):
        for key in [k for k in store if k[0] == target]:
            del store[key]


def _load_relationships(
    db_id: str = _DEFAULT_DB_ID,
    knowledge_dir: Any = _UNSET,
) -> str:
    """Load the inferred join map from disk for one DB, cached by (db_id, dir)."""
    kdir = _resolve_knowledge_dir(db_id, knowledge_dir)
    if kdir is None:
        return ""
    ck = _cache_key(db_id, kdir)
    if ck in _relationships_cache:
        return _relationships_cache[ck]

    path = kdir / "sql_relationships.json"
    result = ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rels = data.get("relationships") if isinstance(data, dict) else data
        if rels:
            grouped: dict[str, list[str]] = {}
            for r in rels:
                frm, fcol = r.get("from_table"), r.get("from_column")
                to, tcol = r.get("to_table"), r.get("to_column")
                if not all((frm, fcol, to, tcol)):
                    continue
                grouped.setdefault(frm, []).append(f"{fcol}->{to}.{tcol}")
            result = "\n".join(
                f"- {table}: {', '.join(edges)}" for table, edges in sorted(grouped.items())
            )
    except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError, ValueError):
        result = ""
    _relationships_cache[ck] = result
    return result


_load_relationships.cache_clear = _relationships_cache.clear  # type: ignore[attr-defined]


def _load_glossary_lines(
    db_id: str = _DEFAULT_DB_ID,
    knowledge_dir: Any = _UNSET,
) -> tuple[str, ...]:
    """Load SQL glossary lines from disk for one DB, cached by (db_id, dir)."""
    kdir = _resolve_knowledge_dir(db_id, knowledge_dir)
    if kdir is None:
        return ()
    ck = _cache_key(db_id, kdir)
    if ck in _glossary_lines_cache:
        return _glossary_lines_cache[ck]

    path = kdir / "sql_glossary.json"
    result: tuple[str, ...] = ()
    try:
        groups = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(groups, dict) and groups:
            lines: list[str] = []
            for concept, syns in groups.items():
                if isinstance(syns, str):
                    synonym_text = syns
                elif isinstance(syns, list):
                    synonym_text = ", ".join(str(item) for item in syns if str(item).strip())
                else:
                    synonym_text = str(syns)

                synonym_text = synonym_text.strip()
                if synonym_text:
                    lines.append(f"- {concept}: {synonym_text}")
            result = tuple(lines)
    except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError, ValueError):
        result = ()
    _glossary_lines_cache[ck] = result
    return result


_load_glossary_lines.cache_clear = _glossary_lines_cache.clear  # type: ignore[attr-defined]


def _load_glossary(
    db_id: str = _DEFAULT_DB_ID,
    knowledge_dir: Any = _UNSET,
) -> str:
    """Full business-term glossary as one text block (all concepts)."""
    return "\n".join(_load_glossary_lines(db_id=db_id, knowledge_dir=knowledge_dir))


def _glossary_meaningful_words(text: str) -> set[str]:
    return {
        w for w in re.findall(r"[a-z0-9]+", text.lower())
        if len(w) >= 3 and w not in _GLOSSARY_STOPWORDS
    }


def _term_matches_query(term_lower: str, query_lower: str, query_words: set[str]) -> bool:
    """Whole-word phrase match, or majority word-overlap for multi-word terms."""
    if re.search(rf"\b{re.escape(term_lower)}\b", query_lower):
        return True
    if " " in term_lower:
        term_words = _glossary_meaningful_words(term_lower)
        if not term_words:
            return False
        overlap = term_words & query_words
        return len(overlap) >= max(1, len(term_words) // 2)
    return False


def _build_business_glossary_for_query(
    query: str,
    *,
    db_id: str = _DEFAULT_DB_ID,
    knowledge_dir: Any = _UNSET,
) -> str:
    """Filter the business-term glossary to concepts relevant to the query."""
    lines = _load_glossary_lines(db_id=db_id, knowledge_dir=knowledge_dir)
    if not lines:
        return ""

    query_lower = query.lower()
    query_words = _glossary_meaningful_words(query_lower)

    matched: list[str] = []
    for line in lines:
        body = line[2:]
        concept, _, synonym_text = body.partition(":")
        candidates = [concept.strip()] + [s.strip() for s in synonym_text.split(",")]
        if any(
            cand and _term_matches_query(cand.lower(), query_lower, query_words)
            for cand in candidates
        ):
            matched.append(line)

    if len(matched) < 2:
        return "\n".join(lines)
    return "\n".join(matched)


def _get_raw_column_glossary(
    db_id: str = _DEFAULT_DB_ID,
    knowledge_dir: Any = _UNSET,
) -> dict:
    """Load column-mapped glossary dict from disk for one DB."""
    kdir = _resolve_knowledge_dir(db_id, knowledge_dir)
    if kdir is None:
        return {}
    ck = _cache_key(db_id, kdir)
    if ck in _column_glossary_cache:
        return _column_glossary_cache[ck]

    path = kdir / "sql_column_glossary.json"
    result: dict = {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            result = data
    except Exception:
        result = {}
    _column_glossary_cache[ck] = result
    return result


_get_raw_column_glossary.cache_clear = _column_glossary_cache.clear  # type: ignore[attr-defined]


def _build_column_glossary_for_query(
    query: str,
    registry: ColumnRegistry | None = None,
    *,
    db_id: str = _DEFAULT_DB_ID,
    knowledge_dir: Any = _UNSET,
) -> str:
    """Filter the column glossary to terms relevant to the query and live schema."""
    data = _get_raw_column_glossary(db_id=db_id, knowledge_dir=knowledge_dir)
    if not data:
        return ""

    query_lower = query.lower()
    query_words = _glossary_meaningful_words(query_lower)

    lines: list[str] = []
    for term, details in data.items():
        term_lower = term.lower().replace("_", " ")
        is_match = _term_matches_query(term_lower, query_lower, query_words)

        if not is_match:
            for syn in details.get("synonyms", []) or []:
                syn_lower = str(syn).lower().strip()
                if syn_lower and _term_matches_query(syn_lower, query_lower, query_words):
                    is_match = True
                    break

        if is_match:
            maps_to = details.get("maps_to")
            if maps_to:
                m = _SIMPLE_TABLE_COLUMN_RE.match(maps_to.strip())
                if m and registry is not None and not registry.has_column(m.group(1), m.group(2)):
                    logger.warning(
                        "Stale glossary entry dropped: '%s' -> '%s' does not "
                        "exist in the live schema.", term, maps_to,
                    )
                    _log_pipeline_event(
                        "stale_glossary_entry_dropped",
                        {"term": term, "maps_to": maps_to},
                        query=query,
                    )
                    continue
                note = details.get("note", "")
                note_str = f" ({note})" if note else ""
                lines.append(f'- "{term}" → {maps_to}{note_str}')

    return "\n".join(lines)
