"""Oracle dialect profile (kept disabled until live-server tests pass)."""

from __future__ import annotations

from src.sql.dialects.base import FormField, SQLDialectProfile

ORACLE_ALLOWED_FUNCTIONS: frozenset[str] = frozenset({
    # Aggregates
    "count", "sum", "avg", "min", "max", "listagg", "median",
    # Math & numeric
    "abs", "ceil", "floor", "round", "trunc", "mod", "power", "sqrt",
    "sign", "greatest", "least",
    # Null / conditional
    "coalesce", "nvl", "nvl2", "nullif", "decode",
    # String
    "lower", "upper", "trim", "ltrim", "rtrim", "length", "substr",
    "instr", "replace", "concat", "initcap", "lpad", "rpad",
    "to_char", "to_number", "to_date", "to_timestamp",
    # Date / time
    "sysdate", "systimestamp", "current_date", "current_timestamp",
    "add_months", "months_between", "extract", "last_day",
    # Type conversion
    "cast",
    # Window functions
    "row_number", "rank", "dense_rank", "ntile", "lag", "lead",
    "first_value", "last_value", "percent_rank", "cume_dist",
})

ORACLE_PROFILE = SQLDialectProfile(
    key="oracle",
    name="Oracle",
    sqlglot_dialect="oracle",
    sqlalchemy_driver="oracle+oracledb",
    default_port=1521,
    enabled=False,
    form_fields=(
        FormField(name="host", label="Host", type="text", required=True, placeholder="127.0.0.1"),
        FormField(name="port", label="Port", type="number", required=True, default=1521),
        FormField(name="database", label="Service name", type="text", required=True, placeholder="FREEPDB1"),
        FormField(name="username", label="Read-only user", type="text", required=True),
        FormField(name="password", label="Password", type="password", required=False, default=""),
    ),
    schema_query="""
        SELECT table_name, column_name, data_type
        FROM user_tab_columns
        ORDER BY table_name, column_id
    """,
    fk_query="",
    date_functions="""
        Today: TRUNC(SYSDATE)
        This month: TO_CHAR(SYSDATE, 'YYYY-MM')
        Last N days: TRUNC(SYSDATE) - N
        Last month: ADD_MONTHS(TRUNC(SYSDATE), -1)
        This year: EXTRACT(YEAR FROM SYSDATE)
        Between two dates: column BETWEEN ADD_MONTHS(TRUNC(SYSDATE), -1) AND TRUNC(SYSDATE)
        Row limiting: FETCH FIRST N ROWS ONLY
        """,
    system_schemas=frozenset({
        "sys",
        "system",
        "ctxsys",
        "mdsys",
        "xdb",
        "dbsnmp",
        "outln",
        "anonymous",
    }),
    function_mode="allowlist",
    allowed_functions=ORACLE_ALLOWED_FUNCTIONS,
    readonly_setup={
        "set_transaction_read_only": True,
        "call_timeout_ms": True,
    },
)
