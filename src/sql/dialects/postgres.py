"""PostgreSQL dialect profile (kept disabled until live-server tests pass)."""

from __future__ import annotations

from src.sql.dialects.base import FormField, SQLDialectProfile

POSTGRES_ALLOWED_FUNCTIONS: frozenset[str] = frozenset({
    # Logical / conditional AST nodes that inherit from exp.Func in SQLGlot
    "and", "or", "not", "case", "if",
    # Aggregates
    "count", "sum", "avg", "min", "max", "bool_and", "bool_or", "logical_and", "logical_or",
    "string_agg", "group_concat", "array_agg", "percentile_cont", "percentile_disc",
    # Math & numeric
    "abs", "ceil", "ceiling", "floor", "round", "trunc", "mod",
    "power", "pow", "sqrt", "sign", "greatest", "least",
    # Null / conditional
    "coalesce", "nullif",
    # String
    "lower", "upper", "trim", "ltrim", "rtrim", "btrim", "length",
    "char_length", "character_length", "substring", "substr", "left",
    "right", "replace", "concat", "concat_ws", "position", "strpos", "str_position",
    "split_part", "initcap", "lpad", "rpad", "to_char", "to_number",
    "to_date", "to_timestamp", "time_to_str", "str_to_time", "str_to_date",
    # Date / time
    "now", "current_date", "current_timestamp", "date_trunc", "timestamp_trunc",
    "date_part", "extract", "age", "make_date", "time_str_to_time", "ts_or_ds_to_date",
    # Type conversion
    "cast", "safe_cast",
    # Window functions
    "row_number", "rank", "dense_rank", "ntile", "lag", "lead",
    "first_value", "last_value", "nth_value", "percent_rank", "cume_dist",
})

POSTGRES_PROFILE = SQLDialectProfile(
    key="postgres",
    name="PostgreSQL",
    sqlglot_dialect="postgres",
    sqlalchemy_driver="postgresql+asyncpg",
    default_port=5432,
    enabled=False,
    form_fields=(
        FormField(name="host", label="Host", type="text", required=True, placeholder="127.0.0.1"),
        FormField(name="port", label="Port", type="number", required=True, default=5432),
        FormField(name="database", label="Database", type="text", required=True, placeholder="postgres"),
        FormField(name="username", label="Read-only user", type="text", required=True),
        FormField(name="password", label="Password", type="password", required=False, default=""),
        FormField(
            name="schema",
            label="Schema (optional)",
            type="text",
            required=False,
            default="public",
            placeholder="public",
        ),
    ),
    schema_query="""
        SELECT table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'public'
        ORDER BY table_name, ordinal_position;
    """,
    fk_query="",
    date_functions="""
        Today: CURRENT_DATE
        This month: DATE_TRUNC('month', CURRENT_DATE)
        Last N days: CURRENT_DATE - (N || ' days')::interval
        Last month: DATE_TRUNC('month', CURRENT_DATE - INTERVAL '1 month')
        This year: EXTRACT(YEAR FROM CURRENT_DATE)
        Between two dates: column BETWEEN CURRENT_DATE - INTERVAL '1 month' AND CURRENT_DATE
        """,
    system_schemas=frozenset({
        "pg_catalog",
        "pg_toast",
        "information_schema",
    }),
    function_mode="allowlist",
    allowed_functions=POSTGRES_ALLOWED_FUNCTIONS,
    readonly_setup={
        "postgresql_readonly": True,
        "statement_timeout_ms": True,
    },
)
