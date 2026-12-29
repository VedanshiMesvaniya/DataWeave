"""MySQL dialect profile."""

from __future__ import annotations

from src.sql.dialects.base import COMMON_DANGEROUS_FUNCTIONS, FormField, SQLDialectProfile

MYSQL_PROFILE = SQLDialectProfile(
    key="mysql",
    name="MySQL",
    sqlglot_dialect="mysql",
    sqlalchemy_driver="mysql+aiomysql",
    default_port=3306,
    enabled=True,
    form_fields=(
        FormField(name="host", label="Host", type="text", required=True, placeholder="127.0.0.1"),
        FormField(name="port", label="Port", type="number", required=True, default=3306),
        FormField(name="database", label="Database", type="text", required=True, placeholder="mydb"),
        FormField(name="username", label="Read-only user", type="text", required=True),
        FormField(name="password", label="Password", type="password", required=False, default=""),
    ),
    schema_query="""
            SELECT table_name, column_name, data_type, column_comment
            FROM information_schema.columns
            WHERE table_schema = DATABASE()
            ORDER BY table_name, ordinal_position;
        """,
    fk_query="""
            SELECT table_name, column_name, referenced_table_name, referenced_column_name
            FROM information_schema.key_column_usage
            WHERE table_schema = DATABASE() AND referenced_table_name IS NOT NULL;
        """,
    date_functions="""
        Today: CURDATE()
        This month: DATE_FORMAT(CURDATE(), '%Y-%m')
        Last N days: CURDATE() - INTERVAL N DAY
        Last month: CURDATE() - INTERVAL 1 MONTH
        This year: YEAR(CURDATE())
        Between two dates: column BETWEEN CURDATE() - INTERVAL 1 MONTH AND CURDATE()
        """,
    system_schemas=frozenset({
        "mysql",
        "information_schema",
        "performance_schema",
        "sys",
    }),
    function_mode="denylist",
    denied_functions=COMMON_DANGEROUS_FUNCTIONS,
    readonly_setup={
        "session_read_only": True,
        "max_execution_time_ms": True,
    },
)
