"""Tests for per-DB knowledge loading and ERP readability rule separation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.sql.dialects import get_dialect_profile
from src.sql.generation import (
    _OUTPUT_READABILITY_RULES,
    _READABILITY_RULES_ERP,
    _READABILITY_RULES_HEAD,
    _READABILITY_RULES_TAIL,
    build_sql_system_prompt,
    readability_rules_for,
)
from src.sql.grounding.glossary import (
    _load_glossary,
    _load_relationships,
    clear_knowledge_cache,
)


def test_readability_rules_split_is_byte_exact() -> None:
    assert _OUTPUT_READABILITY_RULES == (
        _READABILITY_RULES_HEAD + _READABILITY_RULES_ERP + _READABILITY_RULES_TAIL
    )
    assert readability_rules_for(include_erp_rules=True) == _OUTPUT_READABILITY_RULES
    non_erp = readability_rules_for(include_erp_rules=False)
    assert "Financial Year handling" not in non_erp
    assert "Revenue vs. Invoiced/Tax" not in non_erp
    assert "Never return a raw ID column" in non_erp
    assert "Real data values matching this question" in non_erp


@pytest.mark.asyncio
async def test_saved_db_does_not_receive_default_knowledge_or_erp_rules(tmp_path: Path) -> None:
    clear_knowledge_cache()
    prompt = await build_sql_system_prompt(
        query="show total revenue this financial year",
        schema="CREATE TABLE invoices (id INT, amount INT);",
        dialect=get_dialect_profile("sqlite"),
        relationships=_load_relationships(db_id="sales", knowledge_dir=tmp_path),
        column_registry=None,
        db_id="sales",
        knowledge_dir=tmp_path,
        include_erp_rules=False,
        allow_value_sampling=False,
    )
    assert "Financial Year handling" not in prompt
    assert "Revenue vs. Invoiced/Tax" not in prompt
    assert "Business term glossary" not in prompt
    assert "Table relationships" not in prompt
    assert "Column mapping" not in prompt


@pytest.mark.asyncio
async def test_saved_db_loads_only_its_own_knowledge_dir(tmp_path: Path) -> None:
    clear_knowledge_cache()
    dir_a = tmp_path / "db_a"
    dir_a.mkdir()
    (dir_a / "sql_glossary.json").write_text(
        json.dumps({"widget": ["gadget", "thingamajig"]}),
        encoding="utf-8",
    )
    (dir_a / "sql_relationships.json").write_text(
        json.dumps([
            {
                "from_table": "orders",
                "from_column": "widget_id",
                "to_table": "widgets",
                "to_column": "id",
            }
        ]),
        encoding="utf-8",
    )

    assert "widget" in _load_glossary(db_id="db_a", knowledge_dir=dir_a)
    assert "orders: widget_id->widgets.id" in _load_relationships(
        db_id="db_a", knowledge_dir=dir_a
    )
    assert _load_glossary(db_id="db_empty", knowledge_dir=tmp_path) == ""
    assert _load_relationships(db_id="db_empty", knowledge_dir=tmp_path) == ""
