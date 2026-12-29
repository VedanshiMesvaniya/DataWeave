"""SQLite dialect profile."""

from __future__ import annotations

from src.sql.dialects.base import COMMON_DANGEROUS_FUNCTIONS, FormField, SQLDialectProfile

SQLITE_PROFILE = SQLDialectProfile(
    key="sqlite",
    name="SQLite",
    sqlglot_dialect="sqlite",
    sqlalchemy_driver="sqlite+aiosqlite",
    default_port=None,
    enabled=True,
    form_fields=(
        FormField(
            name="path",
            label="Database file (relative to data/databases/)",
            type="text",
            required=True,
            placeholder="sales.db",
            help_text="SQLite files must reside inside data/databases/.",
        ),
    ),
    schema_query="SELECT name, sql FROM sqlite_master WHERE type='table';",
    fk_query="",
    date_functions="""
        Today: date('now')
        This month: strftime('%Y-%m', 'now')
        Last N days: date('now', '-N days')
        Last month: date('now', '-1 month')
        This year: strftime('%Y', 'now')
        Between two dates: column BETWEEN date('now','-1 month') AND date('now')
        """,
    system_schemas=frozenset({"sqlite_master", "sqlite_temp_master"}),
    function_mode="denylist",
    denied_functions=COMMON_DANGEROUS_FUNCTIONS | frozenset({"load_extension"}),
    readonly_setup={
        "mode": "uri_ro",
        "interrupt_on_timeout": True,
    },
)
