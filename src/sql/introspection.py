"""Structured schema introspection via SQLAlchemy Inspector."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import AsyncEngine


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    type: str
    nullable: bool = True
    primary_key: bool = False
    comment: str = ""


@dataclass(frozen=True)
class ForeignKeyInfo:
    from_table: str
    from_column: str
    to_table: str
    to_column: str


@dataclass(frozen=True)
class TableInfo:
    name: str
    columns: tuple[ColumnInfo, ...] = ()
    is_view: bool = False
    comment: str = ""


@dataclass(frozen=True)
class SchemaSnapshot:
    tables: tuple[TableInfo, ...] = ()
    foreign_keys: tuple[ForeignKeyInfo, ...] = ()
    schema_name: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def format_table(self, table: TableInfo) -> str:
        """Render one table in compact prompt format."""
        lines = [f"TABLE {table.name}"]
        if table.comment:
            lines[0] += f"  -- {table.comment}"
        for col in table.columns:
            parts = [f"  {col.name} {col.type}"]
            if col.primary_key:
                parts.append("PK")
            if col.comment:
                parts.append(f"-- {col.comment}")
            lines.append(" ".join(parts))
        return "\n".join(lines)

    def format_foreign_keys(self) -> str:
        """Render foreign-key edges in prompt format."""
        if not self.foreign_keys:
            return ""
        lines = [
            f"  {fk.from_table}.{fk.from_column} -> {fk.to_table}.{fk.to_column}"
            for fk in self.foreign_keys
        ]
        return "Foreign Keys:\n" + "\n".join(lines)

    def format_prompt_text(self) -> str:
        """Render the complete schema snapshot into compact NL2SQL prompt text."""
        body = "\n".join(self.format_table(t) for t in self.tables)
        fks = self.format_foreign_keys()
        if fks:
            return body + ("\n\n" + fks if body else fks)
        return body

    def to_table_texts(self) -> dict[str, str]:
        """Return {table_name: schema_text_with_fks} for Qdrant table sync."""
        fk_map: dict[str, list[str]] = {}
        for fk in self.foreign_keys:
            fk_map.setdefault(fk.from_table, []).append(
                f"  FOREIGN KEY ({fk.from_column}) REFERENCES {fk.to_table}({fk.to_column})"
            )
        result: dict[str, str] = {}
        for table in self.tables:
            text = self.format_table(table)
            if table.name in fk_map:
                text += "\n" + "\n".join(fk_map[table.name])
            result[table.name] = text
        return result


def _inspect_sync(sync_conn: Any, schema: str | None = None) -> SchemaSnapshot:
    inspector = inspect(sync_conn)

    table_names = list(inspector.get_table_names(schema=schema))
    view_names: list[str] = []
    try:
        view_names = list(inspector.get_view_names(schema=schema))
    except NotImplementedError:
        view_names = []

    tables: list[TableInfo] = []
    foreign_keys: list[ForeignKeyInfo] = []

    for name, is_view in [(t, False) for t in table_names] + [(v, True) for v in view_names]:
        if name == "sqlite_sequence":
            continue

        pk_cols: set[str] = set()
        if not is_view:
            try:
                pk_info = inspector.get_pk_constraint(name, schema=schema) or {}
                pk_cols = set(pk_info.get("constrained_columns") or [])
            except Exception:
                pk_cols = set()

        table_comment = ""
        try:
            comment_info = inspector.get_table_comment(name, schema=schema) or {}
            table_comment = (comment_info.get("text") or "").strip()
        except Exception:
            table_comment = ""

        col_infos: list[ColumnInfo] = []
        for col in inspector.get_columns(name, schema=schema):
            col_name = str(col.get("name") or "")
            if not col_name:
                continue
            col_type = str(col.get("type") or "")
            col_infos.append(
                ColumnInfo(
                    name=col_name,
                    type=col_type,
                    nullable=bool(col.get("nullable", True)),
                    primary_key=col_name in pk_cols,
                    comment=str(col.get("comment") or "").strip(),
                )
            )

        tables.append(
            TableInfo(
                name=name,
                columns=tuple(col_infos),
                is_view=is_view,
                comment=table_comment,
            )
        )

        if not is_view:
            try:
                fks = inspector.get_foreign_keys(name, schema=schema) or []
            except Exception:
                fks = []
            for fk in fks:
                ref_table = fk.get("referred_table") or ""
                src_cols = fk.get("constrained_columns") or []
                ref_cols = fk.get("referred_columns") or []
                for sc, rc in zip(src_cols, ref_cols):
                    if ref_table and sc and rc:
                        foreign_keys.append(
                            ForeignKeyInfo(
                                from_table=name,
                                from_column=str(sc),
                                to_table=str(ref_table),
                                to_column=str(rc),
                            )
                        )

    return SchemaSnapshot(
        tables=tuple(tables),
        foreign_keys=tuple(foreign_keys),
        schema_name=schema,
    )


async def introspect_schema(
    engine: AsyncEngine,
    *,
    schema: str | None = None,
) -> SchemaSnapshot:
    """Inspect tables, views, columns, comments, PKs, and FKs via SQLAlchemy."""
    async with engine.connect() as conn:
        return await conn.run_sync(lambda sync_conn: _inspect_sync(sync_conn, schema=schema))
