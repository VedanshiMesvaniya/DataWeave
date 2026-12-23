"""Schema introspection formatting and SQLite foreign-key discovery."""

from __future__ import annotations

from typing import Any

from src.sql.dialects import SQLDialectProfile
from src.sql.executor import run_readonly_query


def format_schema_rows(profile: SQLDialectProfile, rows: list[dict[str, Any]]) -> str:
    """Turn an engine's raw introspection rows into schema text for the NL2SQL prompt.

    Pure function of (dialect profile, rows) — no instance state, no global
    settings — so it can be unit tested directly for each engine.
    """
    if profile.key == "sqlite":
        return "\n\n".join(
            row["sql"] for row in rows if row["name"] != "sqlite_sequence"
        )

    if profile.key == "mysql":
        tables: dict[str, list[str]] = {}
        for row in rows:
            comment = row.get("column_comment") or ""
            suffix = f"  -- {comment}" if comment else ""
            tables.setdefault(row["table_name"], []).append(
                f"  {row['column_name']} {row['data_type']}{suffix}"
            )
        return "\n".join(
            f"TABLE {name}\n" + "\n".join(cols)
            for name, cols in tables.items()
        )

    raise ValueError(f"Unsupported dialect key {profile.key!r}")


def format_fk_rows(rows: list[dict]) -> str:
    if not rows:
        return ""

    lines = [
        f"  {r['table_name']}.{r['column_name']} -> {r['referenced_table_name']}.{r['referenced_column_name']}"
        for r in rows
    ]
    return "Foreign Keys:\n" + "\n".join(lines)


async def fetch_sqlite_foreign_keys(run_query=None) -> list[dict]:
    """Fetch foreign-key relationships from SQLite via PRAGMA foreign_key_list."""
    runner = run_query or run_readonly_query
    tables = await runner(
        "SELECT name FROM sqlite_master WHERE type='table' AND name != 'sqlite_sequence';"
    )
    fks = []
    for row in tables:
        table = row["name"]
        escaped_table = table.replace('"', '""')
        cols = await runner(f'PRAGMA foreign_key_list("{escaped_table}");')
        for c in cols:
            fks.append({
                "table_name": table,
                "column_name": c["from"],
                "referenced_table_name": c["table"],
                "referenced_column_name": c["to"],
            })
    return fks
