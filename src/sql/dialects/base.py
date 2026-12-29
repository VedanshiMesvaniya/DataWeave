"""Base types and helpers for SQL dialect profiles."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from sqlglot import exp

FunctionMode = Literal["denylist", "allowlist"]

COMMON_DANGEROUS_FUNCTIONS: frozenset[str] = frozenset({
    "load_file", "loadfile",
    "sys_eval", "sys_exec", "sys_get",
    "lo_import", "lo_export",
    "benchmark",
    "sleep",
    "get_lock", "release_lock",
    "release_all_locks",
    "is_free_lock", "is_used_lock",
})


@dataclass(frozen=True)
class FormField:
    """Metadata describing a connection form field exposed to the UI."""

    name: str
    label: str
    type: Literal["text", "password", "number", "boolean", "select"] = "text"
    required: bool = True
    default: Any = None
    placeholder: str = ""
    help_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "type": self.type,
            "required": self.required,
            "default": self.default,
            "placeholder": self.placeholder,
            "help_text": self.help_text,
        }


def quote_sql_identifier(identifier: str, sqlglot_dialect: str) -> str:
    """Quote a SQL identifier using SQLGlot for the target dialect."""
    return exp.to_identifier(identifier, quoted=True).sql(dialect=sqlglot_dialect)


@dataclass(frozen=True)
class SQLDialectProfile:
    """Facts and safety policy for one SQL engine."""

    key: str
    name: str
    sqlglot_dialect: str
    schema_query: str
    date_functions: str
    fk_query: str
    sqlalchemy_driver: str = ""
    default_port: int | None = None
    form_fields: tuple[FormField, ...] = ()
    enabled: bool = True
    system_schemas: frozenset[str] = frozenset()
    function_mode: FunctionMode | str = ""
    allowed_functions: frozenset[str] = frozenset()
    denied_functions: frozenset[str] = frozenset()
    readonly_setup: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.function_mode not in ("denylist", "allowlist"):
            raise ValueError(
                f"Dialect profile {self.key!r} must declare function_mode as "
                "'denylist' or 'allowlist'."
            )
        if self.function_mode == "allowlist" and not self.allowed_functions:
            raise ValueError(
                f"Dialect profile {self.key!r} uses allowlist mode but has "
                "no allowed_functions configured."
            )
        if self.function_mode == "denylist" and not self.denied_functions:
            raise ValueError(
                f"Dialect profile {self.key!r} uses denylist mode but has "
                "no denied_functions configured."
            )

    def quote_identifier(self, identifier: str) -> str:
        """Quote an identifier safely for this dialect via SQLGlot."""
        return quote_sql_identifier(identifier, self.sqlglot_dialect)

    def to_engine_dict(self) -> dict[str, Any]:
        """Serialize non-secret engine metadata for /api/databases/engines."""
        return {
            "key": self.key,
            "name": self.name,
            "sqlglot_dialect": self.sqlglot_dialect,
            "default_port": self.default_port,
            "enabled": self.enabled,
            "form_fields": [f.to_dict() for f in self.form_fields],
        }
