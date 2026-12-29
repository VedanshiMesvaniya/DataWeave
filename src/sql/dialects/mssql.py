"""SQL Server (T-SQL) dialect profile (kept disabled until live-server tests pass)."""

from __future__ import annotations

from src.sql.dialects.base import FormField, SQLDialectProfile

MSSQL_ALLOWED_FUNCTIONS: frozenset[str] = frozenset({
    # Logical / conditional AST nodes that inherit from exp.Func in SQLGlot
    "and", "or", "not", "case", "if",
    # Aggregates
    "count", "count_big", "sum", "avg", "min", "max", "string_agg", "group_concat",
    # Math & numeric
    "abs", "ceiling", "ceil", "floor", "round", "sign", "power", "pow", "sqrt",
    # Null / conditional
    "coalesce", "isnull", "nullif", "iif",
    # String
    "lower", "upper", "trim", "ltrim", "rtrim", "len", "length", "datalength",
    "substring", "substr", "left", "right", "replace", "concat", "concat_ws",
    "charindex", "str_position", "patindex", "format", "time_to_str",
    # Date / time
    "getdate", "getutcdate", "sysdatetime", "current_timestamp",
    "dateadd", "date_add", "datediff", "date_diff", "datename", "datepart",
    "year", "month", "day", "eomonth", "last_day", "datefromparts", "date_from_parts",
    "time_str_to_time", "ts_or_ds_to_date",
    # Type conversion
    "cast", "convert", "try_cast", "try_convert", "safe_cast",
    # Window functions
    "row_number", "rank", "dense_rank", "ntile", "lag", "lead",
    "first_value", "last_value", "percent_rank", "cume_dist",
})

MSSQL_PROFILE = SQLDialectProfile(
    key="mssql",
    name="SQL Server",
    sqlglot_dialect="tsql",
    sqlalchemy_driver="mssql+aioodbc",
    default_port=1433,
    enabled=False,
    form_fields=(
        FormField(name="host", label="Host", type="text", required=True, placeholder="127.0.0.1"),
        FormField(name="port", label="Port", type="number", required=True, default=1433),
        FormField(name="database", label="Database", type="text", required=True),
        FormField(name="username", label="Read-only user", type="text", required=True),
        FormField(name="password", label="Password", type="password", required=False, default=""),
        FormField(
            name="encrypt",
            label="Encrypt TLS connection",
            type="boolean",
            required=False,
            default=True,
            help_text="Requires Microsoft ODBC Driver 18 on the app server.",
        ),
        FormField(
            name="trust_server_certificate",
            label="Trust server certificate",
            type="boolean",
            required=False,
            default=False,
            help_text="Keep OFF in production. Only enable for local self-signed dev servers.",
        ),
    ),
    schema_query="""
        SELECT TABLE_NAME AS table_name, COLUMN_NAME AS column_name, DATA_TYPE AS data_type
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = 'dbo'
        ORDER BY TABLE_NAME, ORDINAL_POSITION;
    """,
    fk_query="",
    date_functions="""
        Today: CAST(GETDATE() AS date)
        This month: FORMAT(GETDATE(), 'yyyy-MM')
        Last N days: DATEADD(day, -N, CAST(GETDATE() AS date))
        Last month: DATEADD(month, -1, CAST(GETDATE() AS date))
        This year: YEAR(GETDATE())
        Between two dates: column BETWEEN DATEADD(month, -1, CAST(GETDATE() AS date)) AND CAST(GETDATE() AS date)
        """,
    system_schemas=frozenset({
        "sys",
        "information_schema",
        "master",
        "model",
        "msdb",
        "tempdb",
    }),
    function_mode="allowlist",
    allowed_functions=MSSQL_ALLOWED_FUNCTIONS,
    readonly_setup={
        "driver": "ODBC Driver 18 for SQL Server",
        "encrypt": "yes",
        "trust_server_certificate": False,
        "driver_timeout": True,
    },
)
