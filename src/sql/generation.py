"""SQL prompt construction, model invocation, and output unwrapping."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Awaitable, Callable

from src.core.pipeline_metrics import log_event as _log_pipeline_event
from src.core.provider_client import ProviderRouter
from src.sql.dialects import SQLDialectProfile
from src.sql.grounding.glossary import (
    _build_business_glossary_for_query,
    _build_column_glossary_for_query,
)
from src.sql.grounding.values import EntityValueResolver
from src.sql.safety.columns import ColumnRegistry

logger = logging.getLogger(__name__)

_ABSTAIN_RE = re.compile(r"^\W*no_sql\b", re.IGNORECASE)
_FENCE_RE = re.compile(r"```(?:sql)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
_SQL_START_RE = re.compile(r"\b(SELECT|WITH)\b", re.IGNORECASE)

_READABILITY_RULES_HEAD = """
Output readability rules:
- Never return a raw ID column (e.g. customer_id, product_id, order_id) by itself if a related table has a human-readable name, title, or label for it. JOIN to that table and return the readable value instead of, or alongside, the ID.
- Give every selected column a clear, descriptive alias using AS, so the result is understandable on its own without needing to see the query (e.g. SELECT c.name AS customer_name, SUM(o.amount) AS total_revenue - not SELECT c.name, SUM(o.amount)).
- Name each alias based on what the user actually asked for, ONLY when that wording accurately describes what the column holds (e.g. if the user asked "who spent the most", alias the result as top_customer or total_spent, not c1 or col2). Never invent a label that misrepresents the data - e.g. do not call a product_type_id column "technology_used" just because the word "technology" appeared in the question.
- Include any extra column that adds useful context to the answer (name, category, date, status) even if not strictly required to answer narrowly - the goal is a result a person can read and understand directly, not just the minimum data needed.
- "Most"/"highest"/"best" used in singular form (no number given) means exactly ONE result - apply LIMIT 1. "Top N" means LIMIT N. If the question asks to rank/list multiple items without a specific count, use a sensible default limit (e.g. LIMIT 20) rather than returning every row unbounded.
- Always filter out soft-deleted records (WHERE deleted_at IS NULL, or the table's equivalent) on any table that has a deleted_at column, unless the user explicitly asks to include deleted/inactive records.
"""

_READABILITY_RULES_ERP = """- Financial Year handling: if a specific year is mentioned (e.g. '2024-2025' or '24-25'), join financial_year and filter on financial_year.fyear LIKE '%2024%'. For relative periods like 'this financial year' or 'current fiscal year', filter financial_year.current_year = 'Y'. If no year is specified for an all-time total, do not restrict by financial_year.
- Revenue vs. Invoiced/Tax: calculate standard sales revenue as product sales value SUM(rate * qty) from the sales order line items. If the user specifically asks for invoiced sales, tax-inclusive billing, or GST, use the proforma/invoice tables (grand_total, gst_amount) instead.
"""

_READABILITY_RULES_TAIL = """- When filtering by an entity or location name (customer name, state name, product name, etc.), match against the descriptive text column, not a numeric ID, unless the user gave you the ID directly.
- If the prompt includes a "Real data values matching this question" section, that is the exact spelling/casing/format the value has in the live database right now. Use it verbatim in your WHERE clause (an exact = match, not a guessed spelling) instead of reconstructing your own version of the name/category/status from the user's wording. If no such section is present, or the user's term isn't listed there, fall back to a case-insensitive LIKE/ILIKE match so an unlisted or partial value can still be found.
"""

_OUTPUT_READABILITY_RULES = (
    _READABILITY_RULES_HEAD + _READABILITY_RULES_ERP + _READABILITY_RULES_TAIL
)


def readability_rules_for(*, include_erp_rules: bool) -> str:
    """Return readability rules matching the database policy (byte-exact for default)."""
    if include_erp_rules:
        return _OUTPUT_READABILITY_RULES
    return _READABILITY_RULES_HEAD + _READABILITY_RULES_TAIL


def _unwrap_sql(text: str) -> str:
    """Extract the SQL from an LLM response that may wrap it in a markdown code
    fence or precede it with a prose line ("Here is the query: SELECT ...")."""
    cleaned = re.sub(r"(?s)<think>.*?</think>", "", text).strip()
    if not cleaned and "</think>" in text:
        cleaned = text.split("</think>")[-1].strip()
    text = cleaned if cleaned else text.strip()

    m = _FENCE_RE.search(text)
    if m:
        return m.group(1).strip()
    km = _SQL_START_RE.search(text)
    if km and km.start() > 0:
        return text[km.start():].strip()
    return text.strip()


async def build_sql_system_prompt(
    *,
    query: str,
    schema: str,
    dialect: SQLDialectProfile,
    relationships: str,
    column_registry: ColumnRegistry | None,
    last_error: str | None = None,
    output_readability_rules: str | None = None,
    db_id: str = "default",
    knowledge_dir: Path | None = None,
    include_erp_rules: bool = True,
    run_query: Callable[..., Awaitable[list[dict[str, Any]]]] | None = None,
    allow_value_sampling: bool = True,
) -> str:
    """Assemble the NL2SQL system prompt with schema, links, glossaries, and matched values."""
    system_prompt = f"""You are a {dialect.name} expert. 
Given the following database schema, generate a highly optimized {dialect.name} SELECT statement to answer the user's question.

If nothing in this schema - no table or column - answers ANY part of the
question, respond with exactly the single word NO_SQL and nothing else.

If the question has multiple parts and only SOME relate to this schema,
IGNORE the unrelated parts and write a query for only the part(s) this
schema can answer. Do not try to combine unrelated concepts into one query,
and do not abstain just because part of the question is out of scope -
only respond NO_SQL if NONE of the parts are answerable here.

Return ONLY the raw SQL query, no markdown formatting, no explanations, no backticks.

Schema:
{schema}
"""
    if relationships:
        system_prompt += (
            "\n\nTable relationships (this database has NO foreign-key "
            "constraints — use ONLY these join paths, and never join on or "
            "select a column that a table's schema above does not list):\n"
            f"{relationships}\n"
        )
    rules = (
        output_readability_rules
        if output_readability_rules is not None
        else readability_rules_for(include_erp_rules=include_erp_rules)
    )
    system_prompt += rules

    kdir_arg = knowledge_dir
    if kdir_arg is None and db_id == "default":
        from src.core.config import CONFIG_DIR

        kdir_arg = CONFIG_DIR

    column_glossary = _build_column_glossary_for_query(
        query,
        registry=column_registry,
        db_id=db_id,
        knowledge_dir=kdir_arg,
    )
    if column_glossary:
        system_prompt += (
            "\n\nColumn mapping (use these exact paths — do NOT invent columns):\n"
            f"{column_glossary}"
        )
    business_glossary = _build_business_glossary_for_query(
        query,
        db_id=db_id,
        knowledge_dir=kdir_arg,
    )
    if business_glossary:
        system_prompt += (
            "\n\nBusiness term glossary (user may use these informal terms):\n"
            f"{business_glossary}"
        )
    if dialect.date_functions:
        system_prompt += (
            f"\n\nDate/time syntax for {dialect.name} "
            "(use these exact forms for relative dates like 'last month', 'this year'):\n"
            f"{dialect.date_functions}"
        )

    if allow_value_sampling:
        resolver = EntityValueResolver(
            column_registry,
            dialect,
            db_id=db_id,
            run_query=run_query,
            allow_sampling=allow_value_sampling,
        )
        matched_values = await resolver.resolve(query)
        if matched_values:
            system_prompt += (
                "\n\nReal data values matching this question (these are the "
                "EXACT values that exist in the database right now for the "
                "name/category/status the user mentioned — match on these, "
                "do not invent or reformat your own version of them):\n"
                f"{matched_values}"
            )

    if last_error:
        system_prompt += (
            f"\n\nWARNING: Your previous attempt failed with this error: {last_error}\n"
            "Please fix the SQL query and try again."
        )

    return system_prompt


async def generate_sql(
    *,
    router: ProviderRouter,
    query: str,
    schema: str,
    dialect: SQLDialectProfile,
    relationships: str,
    column_registry: ColumnRegistry | None,
    last_error: str | None = None,
    output_readability_rules: str | None = None,
    db_id: str = "default",
    knowledge_dir: Path | None = None,
    include_erp_rules: bool = True,
    run_query: Callable[..., Awaitable[list[dict[str, Any]]]] | None = None,
    allow_value_sampling: bool = True,
) -> tuple[str, str | None]:
    """Prompt the reasoning LLM to generate SQL. Returns (sql, infra_error)."""
    system_prompt = await build_sql_system_prompt(
        query=query,
        schema=schema,
        dialect=dialect,
        relationships=relationships,
        column_registry=column_registry,
        last_error=last_error,
        output_readability_rules=output_readability_rules,
        db_id=db_id,
        knowledge_dir=knowledge_dir,
        include_erp_rules=include_erp_rules,
        run_query=run_query,
        allow_value_sampling=allow_value_sampling,
    )

    try:
        response = await router.chat(
            task="reasoning",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": query},
            ],
            max_tokens=2048,
        )

        raw = (response or "").strip()

        if _ABSTAIN_RE.match(raw):
            _log_pipeline_event("sql_abstain", {"raw_response": raw[:200]}, query=query)
            return "", None

        sql = _unwrap_sql(raw)
        if not sql or _ABSTAIN_RE.match(sql):
            _log_pipeline_event("sql_abstain", {"raw_response": raw[:200]}, query=query)
            return "", None

        return sql, None
    except Exception as e:
        logger.error(f"Failed to generate SQL: {e}")
        infra_error = str(e) if "All providers exhausted" in str(e) else None
        return "", infra_error
