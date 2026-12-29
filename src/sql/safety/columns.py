"""Schema-Aware Column Registry — validates generated SQL against the real schema.

Built from the same schema text that `_get_schema()` already fetches, so no
extra DB round-trips.  Two validation passes:

1. **Column validation** — every column reference in the SQL is checked against
   the actual columns on the referenced table.  Hallucinated columns are caught
   before they hit the DB, producing a clear retry message ("Column 'x' does
   not exist on table 'y'. Available columns: a, b, c").

2. **Alias validation** — flags misleading aliases where the LLM copies a word
   from the user's question as a column alias even though the underlying
   expression resolves to something semantically different.  This prevents e.g.
   `product_type_id AS technology_used` when the user asked about "technology".
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

logger = logging.getLogger(__name__)


@dataclass
class ValidationResult:
    """Result of validating a generated SQL query against the schema."""

    is_valid: bool
    errors: list[str] = field(default_factory=list)
    hallucinated_columns: list[str] = field(default_factory=list)


class ColumnRegistry:
    """Auto-built index of ``table → {columns}`` from the live schema text.

    Supports both SQLite (``CREATE TABLE`` statements) and MySQL
    (``information_schema.columns`` row format produced by
    ``format_schema_rows``).
    """

    def __init__(self, schema_text: str, dialect: str) -> None:
        self._dialect = dialect
        self._tables: dict[str, set[str]] = {}  # table_name → {col_name (lower)}
        self._tables_original: dict[str, list[str]] = {}  # for display
        self._parse_schema(schema_text)

    @classmethod
    def from_snapshot(cls, snapshot, dialect: str) -> "ColumnRegistry":
        """Build a ColumnRegistry directly from a SQLAlchemy SchemaSnapshot."""
        instance = cls.__new__(cls)
        instance._dialect = dialect
        instance._tables = {}
        instance._tables_original = {}
        for table in snapshot.tables:
            cols = [c.name for c in table.columns if c.name]
            if table.name and cols:
                instance._tables[table.name.lower()] = {c.lower() for c in cols}
                instance._tables_original[table.name.lower()] = cols
        return instance

    # ------------------------------------------------------------------
    # Schema parsing
    # ------------------------------------------------------------------

    def _parse_schema(self, text: str) -> None:
        """Extract table → column mappings from the schema text."""
        if self._dialect == "sqlite":
            self._parse_sqlite(text)
        else:
            # Handle compact "TABLE name\n  col type" format across MySQL,
            # PostgreSQL, SQL Server, Oracle, and any future SQL dialect.
            self._parse_compact_tables(text)

    _CREATE_SPLIT_RE = re.compile(
        r"(?=\bCREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\b)",
        re.IGNORECASE,
    )
    _COL_RE = re.compile(
        r"^\s*[`\"']?(\w+)[`\"']?\s+\w+",
        re.MULTILINE,
    )

    @staticmethod
    def _split_top_level_commas(body: str) -> list[str]:
        parts: list[str] = []
        depth = 0
        start = 0
        for idx, ch in enumerate(body):
            if ch == "(":
                depth += 1
            elif ch == ")" and depth > 0:
                depth -= 1
            elif ch == "," and depth == 0:
                parts.append(body[start:idx])
                start = idx + 1
        parts.append(body[start:])
        return parts

    def _parse_sqlite_fallback_block(self, block: str) -> None:
        header = re.match(
            r"CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
            r"[`\"']?(\w+)[`\"']?\s*\(",
            block,
            re.IGNORECASE,
        )
        if not header:
            return
        table = header.group(1)
        open_idx = header.end() - 1
        depth = 0
        close_idx = -1
        for idx in range(open_idx, len(block)):
            if block[idx] == "(":
                depth += 1
            elif block[idx] == ")":
                depth -= 1
                if depth == 0:
                    close_idx = idx
                    break
        if close_idx == -1:
            return
        body = block[open_idx + 1 : close_idx]
        cols: list[str] = []
        for item in self._split_top_level_commas(body):
            line = item.strip()
            if not line or re.match(
                r"^(PRIMARY\s+KEY|FOREIGN\s+KEY|UNIQUE|CHECK|CONSTRAINT)\b",
                line,
                re.IGNORECASE,
            ):
                continue
            col_match = self._COL_RE.match(line)
            if col_match:
                cols.append(col_match.group(1))
        if cols:
            self._tables[table.lower()] = {c.lower() for c in cols}
            self._tables_original[table.lower()] = cols

    def _parse_sqlite(self, text: str) -> None:
        """Parse CREATE TABLE statements using SQLGlot AST (not a lazy regex).

        Splits semicolon-less sqlite_master dumps per CREATE TABLE statement so
        SQLGlot parses each table cleanly even with VARCHAR(255), DECIMAL(10,2),
        and nested CHECK(...) parentheses.
        """
        chunks = [c.strip() for c in self._CREATE_SPLIT_RE.split(text) if c.strip()]
        for chunk in chunks:
            if not re.match(r"^CREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\b", chunk, re.IGNORECASE):
                continue
            stmt_sql = chunk.rstrip().rstrip(";")
            parsed_ast = None
            try:
                parsed_ast = sqlglot.parse_one(stmt_sql, read="sqlite")
            except Exception:
                parsed_ast = None

            if isinstance(parsed_ast, exp.Create) and isinstance(parsed_ast.this, exp.Schema):
                table = parsed_ast.this.this.name
                cols = [
                    col_def.name
                    for col_def in parsed_ast.this.expressions
                    if isinstance(col_def, exp.ColumnDef) and col_def.name
                ]
                if table and cols:
                    self._tables[table.lower()] = {c.lower() for c in cols}
                    self._tables_original[table.lower()] = cols
                    continue

            self._parse_sqlite_fallback_block(stmt_sql)

    _MYSQL_TABLE_RE = re.compile(
        r"^TABLE\s+(\w+)\s*$",
        re.MULTILINE,
    )
    _MYSQL_COL_RE = re.compile(r"^\s+(\w+)\s+\w+", re.MULTILINE)

    def _parse_compact_tables(self, text: str) -> None:
        """Parse the "TABLE name\\n  col type\\n..." format."""
        blocks = re.split(r"\n(?=TABLE\s)", text)
        for block in blocks:
            table_match = self._MYSQL_TABLE_RE.match(block)
            if not table_match:
                continue
            table = table_match.group(1)
            cols: list[str] = []
            for col_match in self._MYSQL_COL_RE.finditer(block):
                cols.append(col_match.group(1))
            if cols:
                self._tables[table.lower()] = {c.lower() for c in cols}
                self._tables_original[table.lower()] = cols

    _parse_mysql = _parse_compact_tables

    # ------------------------------------------------------------------
    # Column validation
    # ------------------------------------------------------------------

    def tables_original(self) -> dict[str, list[str]]:
        """Read-only view of ``table (lower) -> [column names, original case]``."""
        return self._tables_original

    def has_column(self, table: str, column: str) -> bool:
        """True if `column` is a known column of `table` in the live schema."""
        known_cols = self._tables.get(table.lower())
        if known_cols is None:
            return True
        return column.lower() in known_cols

    def validate_columns(self, sql: str) -> ValidationResult:
        """Check every column reference in the SQL against the schema."""
        if not self._tables:
            return ValidationResult(is_valid=True)

        try:
            ast = sqlglot.parse_one(sql, read=self._dialect)
        except Exception:
            return ValidationResult(is_valid=True)

        table_aliases = self._resolve_table_aliases(ast)
        select_aliases = self._collect_select_aliases(ast)

        errors: list[str] = []
        hallucinated: list[str] = []

        for col_node in ast.find_all(exp.Column):
            col_name = (col_node.name or "").strip()
            if not col_name:
                continue

            table_ref = col_node.table
            if table_ref:
                real_table = table_aliases.get(table_ref.lower(), table_ref.lower())
                known_cols = self._tables.get(real_table)
                if known_cols is not None and col_name.lower() not in known_cols:
                    display_cols = self._tables_original.get(real_table, sorted(known_cols))
                    shown = display_cols[:20]
                    suffix = f" (+{len(display_cols) - 20} more)" if len(display_cols) > 20 else ""
                    errors.append(
                        f"Column '{col_name}' does not exist on table '{real_table}'. "
                        f"Available columns: {', '.join(shown)}{suffix}"
                    )
                    hallucinated.append(f"{real_table}.{col_name}")
            else:
                if col_name.lower() in select_aliases:
                    continue
                from_tables = set(table_aliases.values())
                if from_tables:
                    found_in_any = any(
                        col_name.lower() in (self._tables.get(t) or set())
                        for t in from_tables
                    )
                    if not found_in_any:
                        if self._dialect == "sqlite" and self._is_sqlite_literal_fallback(
                            col_node, from_tables, table_aliases
                        ):
                            continue
                        table_list = ", ".join(sorted(from_tables))
                        errors.append(
                            f"Column '{col_name}' not found in any of the query's tables "
                            f"({table_list}). Check spelling or qualify with table name."
                        )
                        hallucinated.append(col_name)

        return ValidationResult(
            is_valid=len(errors) == 0,
            errors=errors,
            hallucinated_columns=hallucinated,
        )

    def _is_sqlite_literal_fallback(
        self,
        col_node: exp.Column,
        from_tables: set[str],
        table_aliases: dict[str, str],
    ) -> bool:
        """True only if col_node is a double-quoted token being compared
        against a real, known column."""
        if not getattr(col_node.this, "quoted", False):
            return False
        if col_node.table:
            return False

        def _is_known_col(node) -> bool:
            if not isinstance(node, exp.Column):
                return False
            t_ref = node.table
            c_name = (node.name or "").lower()
            if t_ref:
                real_t = table_aliases.get(t_ref.lower(), t_ref.lower())
                return c_name in (self._tables.get(real_t) or set())
            return any(c_name in (self._tables.get(t) or set()) for t in from_tables)

        parent = col_node.parent
        if isinstance(parent, (exp.Binary, exp.Predicate, exp.Like, exp.ILike)):
            other = parent.expression if col_node is parent.this else getattr(parent, "this", None)
            return _is_known_col(other)
        elif isinstance(parent, exp.In):
            if col_node is not parent.this:
                return _is_known_col(parent.this)
        return False

    def _collect_select_aliases(self, ast: exp.Expression) -> set[str]:
        """Collect every SELECT-list alias name declared anywhere in the query."""
        aliases: set[str] = set()
        for select_node in ast.find_all(exp.Select):
            for projection in select_node.expressions:
                if isinstance(projection, exp.Alias) and projection.alias:
                    aliases.add(projection.alias.lower())
        return aliases

    def _resolve_table_aliases(self, ast: exp.Expression) -> dict[str, str]:
        """Build alias → real_table_name mapping from the query's FROM/JOIN."""
        aliases: dict[str, str] = {}
        for table_node in ast.find_all(exp.Table):
            real_name = (table_node.name or "").lower()
            alias = table_node.alias
            if alias:
                aliases[alias.lower()] = real_name
            if real_name:
                aliases[real_name] = real_name
        return aliases

    # ------------------------------------------------------------------
    # Alias validation
    # ------------------------------------------------------------------

    _STOP_WORDS = frozenset({
        "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
        "have", "has", "had", "do", "does", "did", "will", "would", "shall",
        "should", "may", "might", "must", "can", "could", "of", "in", "to",
        "for", "with", "on", "at", "from", "by", "as", "into", "through",
        "and", "or", "but", "not", "no", "all", "each", "every", "both",
        "how", "what", "which", "who", "whom", "this", "that", "these",
        "those", "my", "our", "your", "its", "their", "total", "count",
        "sum", "average", "max", "min", "many", "much", "most", "least",
        "top", "bottom", "first", "last", "per", "by", "show", "list",
        "get", "find", "give", "me", "us", "we", "i",
    })

    _METRIC_WORDS = frozenset({
        "revenue", "sales", "amount", "total", "spent", "cost", "value",
        "turnover", "price", "count", "quantity", "qty", "sum", "avg",
        "quoted", "billed", "invoiced",
    })

    def validate_aliases(self, sql: str, question: str) -> list[str]:
        """Flag aliases that appear to be copied from the question rather than
        derived from what the column actually contains."""
        try:
            ast = sqlglot.parse_one(sql, read=self._dialect)
        except Exception:
            return []

        all_columns = set()
        for cols in self._tables.values():
            all_columns.update(cols)

        question_words = {
            w.lower()
            for w in re.findall(r"\w+", question)
            if w.lower() not in self._STOP_WORDS and len(w) > 2
        }

        warnings: list[str] = []
        for alias_node in ast.find_all(exp.Alias):
            alias_name = alias_node.alias
            if not alias_name or not isinstance(alias_name, str):
                continue

            alias_lower = alias_name.lower()

            if alias_lower in all_columns:
                continue

            alias_words = {
                w.lower()
                for w in re.split(r"[^a-zA-Z]+", alias_name)
                if w.lower() not in self._STOP_WORDS and len(w) > 2
            }
            overlap = alias_words & question_words
            if not overlap:
                continue

            child = alias_node.this
            underlying = ""
            if isinstance(child, exp.Column):
                underlying = child.name or ""
            elif isinstance(child, (exp.Sum, exp.Count, exp.Max, exp.Min, exp.Avg)):
                inner = child.this
                if isinstance(inner, exp.Column):
                    underlying = inner.name or ""

            if not underlying:
                continue

            underlying_words = set(re.findall(r"\w+", underlying.lower()))
            if alias_words & underlying_words:
                continue

            if (alias_words & self._METRIC_WORDS) and (underlying_words & self._METRIC_WORDS):
                continue

            warnings.append(
                f"Alias '{alias_name}' on column '{underlying}' appears derived "
                f"from the question, not the data. Use a descriptive alias based "
                f"on the actual column (e.g. '{underlying}' or "
                f"'{underlying.replace('_id', '_name')}')."
            )

        return warnings
